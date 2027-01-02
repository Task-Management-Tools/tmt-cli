from dataclasses import dataclass
import time
import os
import select
import signal
import subprocess
import resource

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
                    stderr=subprocess.DEVNULL,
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


class Process:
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
        Simple process for tracking time and memory usage.

        Args:
            args (list[str]): The command line argument (include executable).
                The executable must be a valid path from `cwd`.
            time_limit_sec (float): Time limit, in second.
            memory_limit_mib (int): Memory limit, in MiB. Supply resource.RLIM_INFINITY
                for unlimited.
            output_limit_mib (int): Output limit, in MiB. Supply resource.RLIM_INFINITY
                for unlimited.
            stdin (str | int | None): Redirection for stdin (see below).
            stdout (str | int | None): Redirection for stdout (see below).
            stderr (str | int | None): Redirection for stderr (see below).
            cwd (str | None): Working directory for the spawned process.
            env (dict[str, str] | None): Environment variables for the spawned process.
            disable_sigpipe (bool): Whether to run `signal(SIGPIPE, SIG_IGN)` for the
                process.

        Parameters stdin, stdout, and stderr accepts a path (str) or FD (int). Passing
        None makes it share the one with TMT, and should only be used if the process
        does not use that FD at all. Use os.devnull to close it.

        Passing them in the constructor does not guarantee the opening order.
        Use helper functions instead `set_stdin`, `set_stdout` for ordering guarantee.
        """

        self.args = args
        self.config_args: list[str] = []

        deadline = int(time_limit_sec * 1000) + 500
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

    def collect(self) -> "ProcessStats | ProcessFailed":
        retcode = self.popen.wait()
        self.collected = True

        if retcode != 0:
            return ProcessFailed(self.args, self.popen.stderr.read().decode())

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

    def run_and_collect_outputs(
        self, trunc_len: int = 16384
    ) -> tuple[str, str, "ProcessStats | ProcessFailed"]:
        stdout_fd = self.set_stdout_pipe()
        stderr_fd = self.set_stderr_pipe()

        try:
            self.run()
            stdout, stderr = wait_for_outputs(stdout_fd, stderr_fd, trunc_len=trunc_len)
            stat = self.collect()
        finally:
            # We can kill here since this process is not collectable afterwards
            self.terminate()
        return stdout, stderr, stat


@dataclass
class ProcessFailed:
    args: list[str]
    stderr: str

    def add(self, _):
        return self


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

    def add(self, other: "ProcessStats | ProcessFailed"):
        if isinstance(other, ProcessFailed):
            return other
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


def run_procs(procs: list[Process]) -> list[ProcessStats | ProcessFailed]:
    try:
        for p in procs:
            p.run()
        return [p.collect() for p in procs]
    finally:
        for p in procs:
            p.terminate()


def wait_for_outputs(*fds: int, trunc_len: int = 16384):
    """
    Wait and read data from all FDs without blocking them. Truncates all output buffer
    to `trunc_len`.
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
            outputs[fd] = outputs[fd][:trunc_len]
            if len(content) == 0:  # EOF
                remain.remove(fd)
    for fd in fds:
        os.close(fd)

    return [outputs[fd].decode() for fd in fds]
