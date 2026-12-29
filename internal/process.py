from dataclasses import dataclass
import time
import os
import select
import signal
import subprocess
import resource
import platform

from pathlib import Path
import shutil
import hashlib

script_dir = Path(__file__).parent / "run"
exe = script_dir / "runner"

# Okay, so this is kind of ugly, and it is a temporary workaround. Ideally this runner
# should be built once TMT is installed, but we can do that later.
try:
    cc = shutil.which("cc") or shutil.which("gcc") or shutil.which("clang")
    if cc is None:
        print(
            "TMT cannot compile its runner. "
            "Please ensure you have installed a C compiler."
        )
        exit(1)

    tries = 3
    lock_file = script_dir / "runner-lock"
    hash_file = script_dir / "runner-hash"
    src = script_dir / "runner.c"
    exe_tmp = script_dir / "runner-tmp"
    while tries > 0:
        # lock
        try:
            open(lock_file, "x").close()
        except FileExistsError:
            time.sleep(0.1)
            tries -= 1
            continue

        with open(src, "rb") as f:
            src_content = f.read()

        # recompile if hash mismatches
        try:
            src_hash = hashlib.sha512(src_content).hexdigest()
            if (
                not exe.exists()
                or not hash_file.exists()
                or src_hash != hash_file.read_text()
            ):
                subprocess.run(
                    [cc, "-x", "c", "-Os", "-s", "-o", str(exe_tmp), "-"],
                    # stderr=subprocess.DEVNULL,
                    check=True,
                    input=b'#line 1 "runner.c"\n' + src_content,
                )
                exe_tmp.rename(exe)
            hash_file.write_text(src_hash)
        finally:
            if exe_tmp.exists():
                exe_tmp.unlink()
            lock_file.unlink()
        break
    else:
        print(
            "TMT cannot compile its runner. "
            "Either another TMT process is stalling or the installation has a stale lock. "
            f"If this issue persists, remove {lock_file} and try again."
        )
        exit(1)

except KeyboardInterrupt:
    pass

# class Process:
#     def __init__(
#         self,
#         *args,
#         time_limit_sec: float,
#         memory_limit_mib: int,
#         output_limit_mib: int = resource.RLIM_INFINITY,
#         stdin: int | str = None,
#         stdout: int | str = None,
#         stderr: int | str = None,
#         cwd: str | None = None,
#     ):
#         pass


class Process:
    """
    Extending subprocess.Popen.
    """

    def __init__(
        self,
        args: list[str],
        *,
        time_limit_sec: float,
        memory_limit_mib: int = resource.RLIM_INFINITY,
        output_limit_mib: int = resource.RLIM_INFINITY,
        stdin: str | int | None = None,
        stdout: str | int | None = None,
        stderr: str | int | None = None,
        cwd: str | None = None,
        env: dict[str, str] | None = None,
        disable_sigpipe: bool = False,
    ):
        """
        Simple but unsafe process sandbox for running programs and tracking time and
        memory usage.

        Parameters stdin, stdout, and stderr does not guarantee the opening order.
        If needed, use helper functions `set_stdin`, `set_stdout` instead.
        """

        self.args = args
        self.config_args: list[str] = []

        deadline = int(time_limit_sec * 1000)
        deadline += 1000 if platform.system() == "Darwin" else 250
        self.config_args.extend(["t", str(deadline)])

        if memory_limit_mib != resource.RLIM_INFINITY:
            self.config_args.extend(["m", str(memory_limit_mib)])
        if output_limit_mib != resource.RLIM_INFINITY:
            self.config_args.extend(["f", str(output_limit_mib)])

        self.owned_fds: list[int] = []
        if stdin is not None:
            self.set_stdin(stdin)
        if stdout is not None:
            self.set_stdout(stdout)
        if stderr is not None:
            self.set_stderr(stderr)

        if disable_sigpipe:
            self.config_args.extend("p")

        # TODO timedout?
        self.time_limit_sec: float = time_limit_sec
        self.cwd = cwd
        self.env = env

        self.collected = False

    def set_stdin(self, stdin: int | str):
        self.config_args.extend(["i", str(stdin)])
        if isinstance(stdin, int):
            self.owned_fds.append(stdin)

    def set_stdout(self, stdout: int | str):
        self.config_args.extend(["o", str(stdout)])
        if isinstance(stdout, int):
            self.owned_fds.append(stdout)

    def set_stderr(self, stderr: int | str):
        self.config_args.extend(["e", str(stderr)])
        if isinstance(stderr, int):
            self.owned_fds.append(stderr)

    def set_stdin_pipe(self):
        r, w = os.pipe()
        self.set_stdin(r)
        return w

    def set_stdout_pipe(self):
        r, w = os.pipe()
        self.set_stdout(w)
        return r

    def set_stderr_pipe(self):
        r, w = os.pipe()
        self.set_stderr(w)
        return r

    def run(self):
        self.popen = subprocess.Popen(
            [str(exe)] + self.config_args + ["-"] + self.args,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            cwd=self.cwd,
            pass_fds=self.owned_fds,
            env=self.env,
        )
        for fd in self.owned_fds:
            os.close(fd)

    def terminate(self):
        if not self.collected:
            self.popen.send_signal(signal.SIGINT)

    def collect(self):
        retcode = self.popen.wait()
        self.collected = True

        # TODO: this should raise an error; it should be an internal error but not taking the entire TMT down
        if retcode != 0:
            raise AssertionError(
                "Internal error: runner crashed: " + self.popen.stderr.read().decode()
            )

        (
            init_rss_kib,
            final_rss_kib,
            cpu_clock_us,
            wall_clock_us,
            killed,
            exit_code,
            exit_sig,
        ) = tuple(list(map(int, self.popen.stdout.read().decode().split())))

        cpu_time_sec = cpu_clock_us / 1_000_000
        wall_clock_time_sec = wall_clock_us / 1_000_000

        return ProcessStats(
            processes=1,
            cpu_time_sec=cpu_time_sec,
            wall_clock_time_sec=wall_clock_time_sec,
            is_cpu_timed_out=cpu_time_sec > self.time_limit_sec,
            is_wall_timed_out=wall_clock_time_sec > self.time_limit_sec,
            is_timer_triggered=bool(killed),
            max_memory_upper_bound_kib=final_rss_kib,
            max_memory_kib=final_rss_kib if init_rss_kib < final_rss_kib else -1,
            exit_code=exit_code,
            exit_signal=exit_sig,
        )

    def run_and_collect_outputs(self) -> tuple[str, str, "ProcessStats"]:
        # TODO truncation?
        stdout_fd = self.set_stdout_pipe()
        stderr_fd = self.set_stderr_pipe()

        try:
            self.run()
            stdout, stderr = wait_for_outputs(stdout_fd, stderr_fd)
            stat = self.collect()
        finally:
            # We can kill here since this process is not collectable afterwards
            self.terminate()
        return stdout, stderr, stat

    # def wait4(self) -> int | None:
    #     if self.returncode is None:
    #         pid, status, rusage = os.wait4(self.pid, os.WNOHANG)
    #         poll_time = time.monotonic()
    #         if pid != 0:
    #             self.post_wait(poll_time, status, rusage)
    #     elif not isinstance(self.returncode, int):
    #         raise ValueError("Process returncode is not int nor None")
    #     return self.returncode

    # @property
    # def cpu_time_sec(self) -> float:
    #     return self.rusage.ru_utime + self.rusage.ru_stime

    # @property
    # def wall_clock_time_sec(self) -> float:
    #     return self.poll_time - self.popen_time

    # # This is RSS (which is what we acutally want)
    # @property
    # def max_rss_kib(self) -> int:
    #     """
    #     Returns the maximum RSS in KiB.
    #     Note that if we cannot know the exact RSS used (when the max RSS is smaller than the Python process), it will return -1.
    #     That is, if this property is -1, then it means the exact RSS is unknown and likely negligible.
    #     See :prop:`rss_detectable_lb_kib` to get the upper bound of the RSS.
    #     """
    #     if self.rusage.ru_maxrss <= self._prefork_rusage.ru_maxrss:
    #         return -1
    #     if platform.system() == "Darwin":
    #         return (self.rusage.ru_maxrss + 1023) // 1024
    #     return self.rusage.ru_maxrss

    # @property
    # def rss_detectable_lb_kib(self) -> int:
    #     """
    #     Returns the lower bound of the detectable RSS usage in KiB.
    #     """
    #     if platform.system() == "Darwin":
    #         return (self._prefork_rusage.ru_maxrss + 1023) // 1024
    #     return self._prefork_rusage.ru_maxrss

    # # We cannot know with this type of execution, so return -1 instead
    # @property
    # def max_vss_bytes(self) -> int:
    #     return -1

    # @property
    # def exit_signal(self):
    #     return os.WTERMSIG(self.status) if os.WIFSIGNALED(self.status) else 0

    # @property
    # def exit_code(self):
    #     return os.WEXITSTATUS(self.status) if os.WIFEXITED(self.status) else 0

    # @property
    # def is_signaled_exit(self):
    #     return os.WIFSIGNALED(self.status)

    # @property
    # def is_cpu_timedout(self):
    #     return self.cpu_time_sec > self.time_limit_sec

    # @property
    # def is_wall_clock_timedout(self):
    #     return self.wall_clock_time_sec > self.time_limit_sec

    # @property
    # def is_timedout(self):
    #     return self.is_cpu_timedout or self.is_wall_clock_timedout


@dataclass
class ProcessStats:
    processes: int

    cpu_time_sec: float
    wall_clock_time_sec: float

    is_cpu_timed_out: bool
    is_wall_timed_out: bool
    # This is useful to know whether the process may run longer if unkilled
    is_timer_triggered: bool

    # Upper bound exists because Python RSS is preserved across exec
    max_memory_upper_bound_kib: int
    max_memory_kib: int

    exit_code: int
    exit_signal: int

    @property
    def is_timed_out(self):
        return self.is_cpu_timed_out or self.is_wall_timed_out

    @classmethod
    def empty(cls):
        return cls(
            processes=0,
            cpu_time_sec=0.0,
            wall_clock_time_sec=0.0,
            is_cpu_timed_out=False,
            is_wall_timed_out=False,
            is_timer_triggered=False,
            max_memory_upper_bound_kib=0.0,
            max_memory_kib=0.0,
            exit_code=0,
            exit_signal=0,
        )

    # @classmethod
    # def collect(cls, process: Process):
    #     return cls(
    #         processes=1,
    #         cpu_time_sec=process.cpu_time_sec,
    #         wall_clock_time_sec=process.wall_clock_time_sec,
    #         timer_triggered=process.timer_triggered,
    #         max_memory_upper_bound_kib=process.rss_detectable_lb_kib,
    #         max_memory_kib=process.max_rss_kib,
    #         exit_code=process.exit_code,
    #         exit_signal=process.exit_signal,
    #     )

    def add(self, other: "ProcessStats"):
        self.processes += other.processes
        self.cpu_time_sec += other.cpu_time_sec
        self.wall_clock_time_sec = max(
            self.wall_clock_time_sec, other.wall_clock_time_sec
        )
        self.is_cpu_timed_out = self.is_cpu_timed_out or other.is_cpu_timed_out
        self.is_wall_timed_out = self.is_wall_timed_out or other.is_wall_timed_out
        self.is_timer_triggered = self.is_timer_triggered or other.is_timer_triggered
        self.max_memory_upper_bound_kib = max(
            self.max_memory_upper_bound_kib, other.max_memory_upper_bound_kib
        )
        self.max_memory_kib = max(self.max_memory_kib, other.max_memory_kib)
        if not self.exit_code and not self.exit_signal:
            self.exit_code = other.exit_code
            self.exit_signal = other.exit_signal


def run_procs(procs: list[Process]) -> list[ProcessStats]:
    try:
        for p in procs:
            p.run()
        return [p.collect() for p in procs]
    finally:
        for p in procs:
            p.terminate()


def wait_for_outputs(*fds: int, truncate_length: int = 16384):
    """
    TODO
    """

    outputs: dict[int, bytes] = {fd: b"" for fd in fds}

    for fd in fds:
        os.set_blocking(fd, False)

    remain = [fd for fd in fds]
    while len(remain):
        avails = select.select(remain, [], [], 1.0)[0]
        for fd in avails:
            content = os.read(fd, 8192)
            outputs[fd] += content
            outputs[fd] = outputs[fd][:truncate_length]
            if len(content) == 0:  # EOF
                remain.remove(fd)
    for fd in fds:
        os.close(fd)

    return [outputs[fd].decode() for fd in fds]
