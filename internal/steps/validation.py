import os
import shutil
from pathlib import Path

from internal.context import JudgeConvention, TMTContext, SandboxDirectory
from internal.compilation import (
    make_compile_wildcard,
    make_clean,
    get_run_single_command,
)
from internal.outcomes import CompilationResult, GenerationResult, ExecutionOutcome
from internal.process import Process, ProcessFailed, run_procs
from internal.exceptions import TMTMissingFileError
from internal.steps.utils import requires_sandbox


class ValidationStep:
    def __init__(self, *, context: TMTContext, sandbox: SandboxDirectory | None):
        self.context = context
        self.limits = context.config  # for short hand reference
        self.sandbox = sandbox
        if self.sandbox:
            self.workdir = self.sandbox.validation
            self.workdir.create()

    @requires_sandbox
    def compile(self) -> CompilationResult:
        comp_result = make_compile_wildcard(
            directory=self.context.path.validator,
            context=self.context,
            executable_stack_size_mib=self.limits.trusted_step_memory_limit_mib,
        )
        comp_result.dump_to_logs(self.context.log_directory, "validator")
        return comp_result

    def clean_up(self):
        make_clean(directory=self.context.path.validator)

    @requires_sandbox
    def run_validator(
        self,
        result: GenerationResult,
        commands: list[list[str]],
        code_name: str,
        extra_input_exts: list[str],
    ) -> None:
        """
        commands should contain all validators all at once (without piping the input file).
        extra_input_ext specifies a list of input extensions, which are the extra files generated through the generator stage.

        This function should not raise any error except for the internal logic failed.
        """
        # Prepare directories
        os.makedirs(self.context.path.logs_generation, exist_ok=True)

        # There might be failed validation files lingering in the filesystem; remove them.
        self.workdir.clean()

        input_filename = self.context.construct_input_filename(code_name)
        expected_exitcode = (
            42 if self.context.config.judge_convention is JudgeConvention.ICPC else 0
        )

        try:
            # Preprocess, could raise FileNotFound error in case validator does not exist
            for i in range(len(commands)):
                validation_command = get_run_single_command(
                    context=self.context,
                    directory=self.context.path.validator_build,
                    executable_filename_base=commands[i][0],
                    executable_stack_size_mib=self.limits.trusted_step_memory_limit_mib,
                )
                if validation_command is None:
                    raise TMTMissingFileError("validator", commands[i][0])
                commands[i] = validation_command + commands[i][1:]

            try:
                for i, command in enumerate(commands, 1):
                    # Prepare files
                    if len(commands) == 1:
                        output_filename = f"{code_name}.val.out"
                        error_filename = f"{code_name}.val.err"
                    else:
                        output_filename = f"{code_name}.val.{i}.out"
                        error_filename = f"{code_name}.val.{i}.err"

                    sandbox_input_file = self.workdir.file(input_filename)
                    sandbox_output_file = self.workdir.file(output_filename)
                    sandbox_error_file = self.workdir.file(error_filename)

                    # Copy input and extra inputs
                    shutil.copy(
                        os.path.join(self.context.path.testcases, input_filename),
                        sandbox_input_file,
                    )
                    sandbox_extra_files = []
                    for ext in extra_input_exts:
                        extra_filename = self.context.construct_test_filename(
                            code_name, ext
                        )
                        sandbox_extra_file = self.workdir.file(extra_filename)
                        shutil.copy(
                            os.path.join(self.context.path.testcases, extra_filename),
                            sandbox_extra_file,
                        )
                        sandbox_extra_files.append(sandbox_extra_file)

                    # Run validator
                    validator = Process(
                        command,
                        stdin=sandbox_input_file,
                        stdout=sandbox_output_file,
                        stderr=sandbox_error_file,
                        time_limit_sec=self.limits.trusted_step_time_limit_sec,
                        memory_limit_mib=self.limits.trusted_step_memory_limit_mib,
                        cwd=self.workdir.path,
                    )

                    (stat,) = run_procs([validator])

                    # Clean up input and extra files
                    for file in [sandbox_input_file] + sandbox_extra_files:
                        if os.path.exists(file):
                            os.unlink(file)

                    # Touch both output and error, in case they are removed
                    Path(sandbox_output_file).touch()
                    Path(sandbox_error_file).touch()
                    shutil.move(
                        sandbox_output_file,
                        os.path.join(
                            self.context.path.logs_generation, output_filename
                        ),
                    )
                    shutil.move(
                        sandbox_error_file,
                        os.path.join(self.context.path.logs_generation, error_filename),
                    )

                    # Check if validator succeed
                    if isinstance(stat, ProcessFailed):
                        result.input_validation = ExecutionOutcome.FAILED
                        result.reason = f"Runner failed: {stat.stderr}"
                        return

                    if stat.is_timed_out:
                        result.input_validation = ExecutionOutcome.TIMEDOUT
                        result.reason = (
                            f"Validator command {command} timed-out "
                            f"(time consumed: {stat.wall_clock_time_sec}). "
                            "If it is expected, consider raising trusted step time limit."
                        )
                        return

                    elif stat.exit_signal:
                        result.input_validation = ExecutionOutcome.CRASHED
                        result.reason = (
                            f"Validator command {command} aborted with signal "
                            f"(exit signal: {stat.exit_signal}). "
                            "This could be out-of-memory crash, see trusted step memory limit for more information."
                        )
                        return

                    elif stat.exit_code != expected_exitcode:
                        result.input_validation = ExecutionOutcome.FAILED

                        command[0] = os.path.basename(command[0])

                        with open(
                            os.path.join(
                                self.context.path.logs_generation, error_filename
                            ),
                            "r",
                        ) as f:
                            lines = f.readlines()
                            lastline = lines[-1].rstrip("\n") if lines else None

                        if lastline is None:
                            result.reason = (
                                f"Validation failed on validation command `{' '.join(command)}': "
                                f"expecting exitcode {expected_exitcode}"
                            )
                        else:
                            result.reason = lastline
                        return

            except FileNotFoundError as exception:
                # We can simply raise, since there will be no processes left
                raise exception

            result.input_validation = ExecutionOutcome.SUCCESS
            return

        except FileNotFoundError as err:
            result.input_validation = ExecutionOutcome.CRASHED
            result.reason = f"File {err.filename} not found: {err.strerror}"
            return
