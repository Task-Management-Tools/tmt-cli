import os
import shutil
import signal

from internal.compilation import (
    make_compile_wildcard,
    make_clean,
    get_run_single_command,
)
from internal.context import TMTContext, SandboxDirectory
from internal.process import Process, ProcessFailed, run_procs
from internal.outcomes import CompilationResult, GenerationResult, ExecutionOutcome
from internal.exceptions import TMTMissingFileError
from internal.steps.utils import requires_sandbox


class GenerationStep:
    def __init__(self, *, context: TMTContext, sandbox: SandboxDirectory | None):
        self.context = context
        self.limits = context.config  # for short hand reference
        self.sandbox = sandbox
        if self.sandbox:
            self.workdir = self.sandbox.generation
            self.workdir.create()

    @requires_sandbox
    def compile(self) -> CompilationResult:
        comp_result = make_compile_wildcard(
            directory=self.context.path.generator,
            context=self.context,
            executable_stack_size_mib=self.limits.trusted_step_memory_limit_mib,
        )
        comp_result.dump_to_logs(self.context.log_directory, "generator")
        return comp_result

    def clean_up(self):
        make_clean(directory=self.context.path.generator)

    @requires_sandbox
    def run_generator(
        self, commands: list[list[str]], code_name: str, extra_output_exts: list[str]
    ) -> GenerationResult:
        """
        This function only raises Exception for internal errors.
        """
        # Unhandled: they are internal errors
        os.makedirs(self.context.path.logs_generation, exist_ok=True)
        os.makedirs(self.context.path.testcases, exist_ok=True)
        self.workdir.clean()

        testcase_extra = [
            self.context.construct_test_filename(code_name, ext)
            for ext in extra_output_exts
        ]

        result = GenerationResult()
        # TODO: should be True when config answer_generation is generator.
        generates_output = False
        try:
            # Filenames
            testcase_input = self.context.construct_input_filename(code_name)
            testcase_output = self.context.construct_output_filename(code_name)
            sandbox_testcase_input = self.workdir.file(testcase_input)
            sandbox_testcase_output = self.workdir.file(testcase_output)

            sandbox_testcase_extra = []
            sandbox_logs = []

            for file in testcase_extra:
                sandbox_file = self.workdir.file(file)
                sandbox_testcase_extra.append(sandbox_file)

            start_parsing_index = 0

            # Preprocess: replace manual
            # TODO fix this
            if commands[0][0] == "manual":
                if len(commands[0]) == 2:
                    commands[0] = [
                        shutil.which("cat"),
                        self.context.path.replace_with_manual(commands[0][1]),
                    ]
                    start_parsing_index = 1
                elif len(commands[0]) == 3:
                    commands = [
                        [
                            shutil.which("cp"),
                            self.context.path.replace_with_manual(commands[0][2]),
                            sandbox_testcase_output,
                        ],
                        [
                            shutil.which("cat"),
                            self.context.path.replace_with_manual(commands[0][1]),
                        ],
                    ] + commands[1:]
                    start_parsing_index = 2
                    result.is_output_forced = True

            # Preprocess: replace manual files
            for i in range(start_parsing_index, len(commands)):
                generator_command = get_run_single_command(
                    context=self.context,
                    directory=self.context.path.generator_build,
                    executable_filename_base=commands[i][0],
                    executable_stack_size_mib=self.limits.trusted_step_memory_limit_mib,
                )
                if generator_command is None:
                    raise TMTMissingFileError("generator", commands[i][0])

                commands[i] = generator_command + commands[i][1:]

            # Launch each command, chaining stdin/stdout
            generator_procs: list[Process] = []

            last_pipe: int = -1
            for i, command in enumerate(commands, 1):
                sandbox_err_file_base = (
                    f"{code_name}.gen.{i}.err"
                    if len(commands) > 1
                    else f"{code_name}.gen.err"
                )
                sandbox_err_file = self.workdir.file(sandbox_err_file_base)
                sandbox_logs.append(sandbox_err_file)

                proc = Process(
                    command,
                    cwd=self.workdir.path,
                    stderr=sandbox_err_file,
                    time_limit_sec=self.limits.trusted_step_time_limit_sec,
                    memory_limit_mib=self.limits.trusted_step_memory_limit_mib,
                )
                # stdin is closed (first command) or last pipe (other commands)
                if i == 1:
                    proc.set_stdin(os.devnull)
                else:
                    proc.set_stdin(last_pipe)
                # stdout is the file (last command) or a pipe (other commands)
                if i == len(commands):
                    proc.set_stdout(sandbox_testcase_input)
                else:
                    last_pipe = proc.set_stdout_pipe()

                generator_procs.append(proc)

            stats = run_procs(generator_procs)

            # Move testcase input
            shutil.move(
                sandbox_testcase_input,
                os.path.join(self.context.path.testcases, testcase_input),
            )
            # If testcase output was generated, use this output
            if os.path.exists(sandbox_testcase_output) and os.path.isfile(
                sandbox_testcase_output
            ):
                shutil.move(
                    sandbox_testcase_output,
                    os.path.join(self.context.path.testcases, testcase_output),
                )
                generates_output = True
                if sandbox_testcase_output in sandbox_testcase_extra:
                    sandbox_testcase_extra.remove(sandbox_testcase_output)

            # Move extra files
            for file in sandbox_testcase_extra:
                shutil.move(
                    file,
                    os.path.join(self.context.path.testcases, os.path.basename(file)),
                )

            # Move logs
            for file in sandbox_logs:
                shutil.move(
                    file,
                    os.path.join(
                        self.context.path.logs_generation, os.path.basename(file)
                    ),
                )

            # Check generation program status
            result.input_generation = ExecutionOutcome.SUCCESS

            for i, stat in enumerate(stats):
                if isinstance(stat, ProcessFailed):
                    result.input_generation = ExecutionOutcome.FAILED
                    result.reason = f"Runner failed: {stat.stderr}"
                    return result

                if stat.is_timed_out:
                    result.input_generation = ExecutionOutcome.TIMEDOUT

                    for command in commands:
                        command[0] = os.path.basename(command[0])
                    full_command = " | ".join(
                        [" ".join(command) for command in commands]
                    )
                    result.reason = (
                        f"Generator command `{full_command}' timed-out "
                        f"(time consumed: {stat.wall_clock_time_sec:3f}). "
                        "If it is expected, consider raising trusted step time limit."
                    )

                elif stat.exit_code or stat.exit_signal != 0:
                    result.input_generation = ExecutionOutcome.CRASHED

                    command = commands[i]
                    command[0] = os.path.basename(command[0])

                    if stat.exit_signal:
                        result.reason = (
                            f"Generator command `{' '.join(command)}' crashed "
                            f"(killed by signal {signal.strsignal(stat.exit_signal)}). "
                            "This could be out-of-memory crash, see trusted step memory limit for more information."
                        )
                    else:
                        result.reason = (
                            f"Generator command `{' '.join(command)}' crashed "
                            f"(exit code {stat.exit_code}). "
                            "This could be out-of-memory crash, see trusted step memory limit for more information."
                        )

        # If at any point some curcial file is missing, then the generation step must be wrong.
        except FileNotFoundError as err:
            result.input_generation = ExecutionOutcome.FAILED
            result.reason = f"File {err.filename} not found: {err.strerror}"

        if generates_output:
            result.output_generation = ExecutionOutcome.SKIPPED_SUCCESS
        return result
