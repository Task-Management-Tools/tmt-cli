import os

from internal.context import TMTContext
from internal.outcomes import (
    CompilationOutcome,
    EvaluationOutcome,
    EvaluationOutcomeGroup,
    EvaluationResult,
    EvaluationStats,
    ExecutionOutcome,
    TestsetResult,
)
from .base import Formatter


class PlainFormatter(Formatter):
    """
    Implements formatting behavior in the terminals.
    """

    def __init__(self):
        super().__init__()

        self.terminal_width: int | None
        try:
            self.terminal_width = os.get_terminal_size().columns
        except OSError:  # If stdout is not a terminal
            self.terminal_width = None
        self.cursor = 0

    def advance_cursor(self, num):
        if self.terminal_width is not None:
            self.cursor = (self.cursor + num) % self.terminal_width

    def print(self, *args, endl=False):
        # TODO: do we support endline in text?
        for arg in args:
            if not isinstance(arg, self.AnsiSequence):
                self.advance_cursor(len(str(arg)))

        if endl:
            self.cursor = 0
        print(*args, sep="", flush=True, end=("\n" if endl else ""))

    def print_preserve_offset(self, *args, endl=False):
        if self.terminal_width is None:
            self.print(*args, endl=endl)
            return

        # TODO: configurable via TMT config
        if self.terminal_width - self.cursor >= 32:
            pad = self.cursor
            for arg in args:
                if isinstance(arg, self.AnsiSequence):
                    print(str(arg))
                    continue
                remain = str(arg)
                idx = 0
                while idx < len(remain):
                    batch = min(self.terminal_width - self.cursor, len(remain) - idx)

                    print(remain[idx : idx + batch], end="")
                    self.advance_cursor(batch)
                    idx += batch

                    if self.cursor == 0:
                        print(" " * pad, end="")
                        self.advance_cursor(pad)
            self.print(endl=endl)
        else:
            self.print(*args, endl=endl)

    def print_fixed_width(self, *args, width, endl=False):
        total_length = 0
        for arg in args:
            if not isinstance(arg, self.AnsiSequence):
                total_length += len(str(arg))
        pad = " " * max(0, width - total_length)

        self.print(*args, pad, endl=endl)

    def print_compile_result(self, result, name: str = "", endl: bool = True):
        match result.verdict:
            case CompilationOutcome.FAILED:
                self.print("[", self.ANSI_RED, "FAIL", self.ANSI_RESET, "]")
            case CompilationOutcome.TIMEDOUT:
                self.print("[", self.ANSI_RED, "CTLE", self.ANSI_RESET, "]")
            case CompilationOutcome.SKIPPED:
                self.print("[", self.ANSI_GREY, "SKIP", self.ANSI_RESET, "]")
            case CompilationOutcome.SUCCESS:
                if result.standard_error.find("warning") > 0:
                    self.print("[", self.ANSI_YELLOW, "WARN", self.ANSI_RESET, "]")
                else:
                    self.print("[", self.ANSI_GREEN, "OK", self.ANSI_RESET, "]  ")
            case _:
                raise ValueError("Invaid enum")

        if len(name):
            self.print(" " * 2, name)

        if result:
            if endl:
                self.println()
            return

        self.println()
        self.print(
            self.ANSI_YELLOW,
            "exit-code: ",
            self.ANSI_RESET,
            result.exit_status,
            endl=True,
        )
        if result.standard_output.strip() != "":
            self.print(self.ANSI_YELLOW, "standard output:", self.ANSI_RESET, endl=True)
            self.print(result.standard_output, endl=True)
        if result.standard_error.strip() != "":
            self.print(self.ANSI_YELLOW, "standard error:", self.ANSI_RESET, endl=True)
            self.print(result.standard_error, endl=True)

    def print_exec_result(self, result):
        WIDTH = 7

        def format(color: str, content: str):
            return "[", color, content, self.ANSI_RESET, "]"

        if result is ExecutionOutcome.SUCCESS:
            self.print_fixed_width(*format(self.ANSI_GREEN, "OK"), width=WIDTH)
        elif result is ExecutionOutcome.CRASHED:
            self.print_fixed_width(*format(self.ANSI_PURPLE, "RTE"), width=WIDTH)
        elif result is ExecutionOutcome.FAILED:  # This is validation failed
            self.print_fixed_width(*format(self.ANSI_RED, "FAIL"), width=WIDTH)
        elif result is ExecutionOutcome.TIMEDOUT:
            self.print_fixed_width(*format(self.ANSI_BLUE, "TLE"), width=WIDTH)
        elif (
            result is ExecutionOutcome.SKIPPED
            or result is ExecutionOutcome.SKIPPED_SUCCESS
        ):
            self.print_fixed_width(*format(self.ANSI_GREY, "SKIP"), width=WIDTH)
        else:
            raise ValueError(f"Unexpected ExecutionOutcome {result}")

    def print_checker_status(self, result):
        # TODO: determine the real checker status, since TIOJ new-style checker runs even if the solution fails

        def print_result(checker_color: str, checker_status: str):
            self.print_fixed_width(
                "[", checker_color, checker_status, self.ANSI_RESET, "]", width=8
            )

        if result.verdict in EvaluationOutcomeGroup.ACCEPTED:
            return print_result(self.ANSI_GREEN, "OK")
        elif result.verdict in EvaluationOutcomeGroup.PARTIAL:
            return print_result(self.ANSI_GREEN, "OK")
        elif result.verdict in EvaluationOutcomeGroup.WRONG_ANSWER:
            return print_result(self.ANSI_GREEN, "OK")
        elif result.verdict in EvaluationOutcomeGroup.TIMEOUT:
            return print_result(self.ANSI_GREY, "SKIP")
        elif result.verdict in EvaluationOutcomeGroup.RUNTIME_ERROR:
            return print_result(self.ANSI_GREY, "SKIP")
        elif result.verdict in EvaluationOutcomeGroup.OUTPUT_LIMIT:
            return print_result(self.ANSI_GREY, "SKIP")
        elif result.verdict in EvaluationOutcomeGroup.JUDGE_ERROR:
            return print_result(self.ANSI_RED_BG, "FAIL")
        else:
            raise ValueError(f"Unexpected EvaluationOutcome {result.verdict}")

    def get_verdict_color(self, verdict: EvaluationOutcome):
        if verdict in EvaluationOutcomeGroup.ACCEPTED:
            return self.ANSI_GREEN
        elif verdict in EvaluationOutcomeGroup.PARTIAL:
            return self.ANSI_YELLOW
        elif verdict in EvaluationOutcomeGroup.WRONG_ANSWER:
            return self.ANSI_RED
        elif verdict in EvaluationOutcomeGroup.TIMEOUT:
            return self.ANSI_BLUE
        elif verdict in EvaluationOutcomeGroup.RUNTIME_ERROR:
            return self.ANSI_PURPLE
        elif verdict in EvaluationOutcomeGroup.OUTPUT_LIMIT:
            return self.ANSI_ORANGE
        elif verdict in EvaluationOutcomeGroup.JUDGE_ERROR:
            return self.ANSI_RED
        else:
            raise ValueError(f"Unexpected EvaluationOutcome {verdict}")

    def print_testcase_verdict(
        self,
        result: EvaluationResult,
        context: "TMTContext",
        print_reason: bool = False,
    ):
        # TODO: determine the real checker status, since TIOJ new-style checker runs even if the solution fails

        verdict_display = result.feedback

        self.print(self.get_verdict_color(result.verdict))

        if context.config.judge_convention.display_score:
            self.print(f"{result.score:<6.4g}  ")

        self.print_fixed_width(verdict_display, self.ANSI_RESET, " ", width=16)
        if print_reason:
            self.print_preserve_offset(result.reason)

    def format_time_usage(self, time_sec: float, is_timer_triggered: bool):
        if is_timer_triggered:
            return f"> {time_sec:.3f}".rjust(7) + " s"
        else:
            return f"{time_sec:.3f}".rjust(7) + " s"

    def format_memory_usage(self, max_memory_kib: int, max_memory_upper_bound_kib: int):
        if max_memory_kib < max_memory_upper_bound_kib:
            return (
                self.ANSI_GREY,
                f"< {max_memory_upper_bound_kib // 1024:3} MiB",
                self.ANSI_RESET,
            )
        else:
            return f"{max_memory_kib / 1024:5.4g} MiB"

    def format_points(self, point: float):
        return f"{point:.2f}".rstrip("0").rstrip(".")

    def print_exec_details(
        self, result: EvaluationStats | EvaluationResult, context
    ) -> None:
        stats = result.run_stats
        self.print(
            self.format_time_usage(stats.cpu_time_sec, stats.timer_triggered),
            self.ANSI_RESET,
        )
        self.print(" / ")
        self.print(
            *self.format_memory_usage(
                stats.max_memory_kib, stats.max_memory_upper_bound_kib
            )
        )
        self.print(" " * 2)

    def print_testset_summary(
        self,
        results: list[TestsetResult],
        overall: TestsetResult,
        context: "TMTContext",
    ):

        if context.config.judge_convention.display_testsets:
            self.println("Testset summary")
        else:
            self.println("Subtask summary")

        name_width = score_width = full_score_width = 0

        for r in results:
            name_width = max(name_width, len(r.testset_name))
            if r.max_score is not None:
                score_width = max(score_width, len(self.format_points(r.score)))
                full_score_width = max(
                    full_score_width, len(self.format_points(r.max_score))
                )

        score_width = max(score_width, len(self.format_points(overall.score)))
        assert overall.max_score is not None
        full_score_width = max(
            full_score_width, len(self.format_points(overall.max_score))
        )

        sol_config = context.config.solution

        def print_testset(ts: TestsetResult):
            # Name
            self.print(" " * 4, ts.testset_name.ljust(name_width), " " * 4)

            # Its score would be wrong if only some of its testcases were run.
            if ts.skipped_testcases > 0:
                self.println(" " * 7, "[", self.ANSI_GREY, "SKIP", self.ANSI_RESET, "]")
                return

            if ts.num_testcases == 0:
                self.println(self.ANSI_RED, " " * 7, "(empty)", self.ANSI_RESET)
                return

            # Max time & memory
            time_color = (
                self.ANSI_BLUE
                if ts.all_verdicts.intersection(
                    EvaluationOutcomeGroup.TIMEOUT.outcome_list
                )
                else self.ANSI_RESET
            )
            self.print(
                time_color,
                self.format_time_usage(ts.max_cpu_time_sec, ts.is_timer_triggered),
                self.ANSI_RESET,
            )
            self.print(" / ")
            self.print(
                self.ANSI_PURPLE
                if ts.max_memory_kib > sol_config.memory_limit_kib
                else "",
                *self.format_memory_usage(
                    ts.max_memory_kib, ts.max_memory_upper_bound_kib
                ),
                self.ANSI_RESET,
            )
            self.print(" " * 4)

            # Score
            if context.config.judge_convention.display_score:
                if ts.verdict == EvaluationOutcome.ACCEPTED:
                    score_color = self.ANSI_GREEN
                # When the scoring summary is different, it is partial if it obtains any score,
                # or it has the partial verdict (if the testset is 0 score)
                elif ts.score > 0 or ts.verdict == EvaluationOutcome.PARTIAL:
                    score_color = self.ANSI_YELLOW
                else:
                    score_color = self.ANSI_RESET

                assert ts.max_score is not None
                self.print(
                    score_color,
                    self.format_points(ts.score).rjust(score_width),
                    " / ",
                    self.format_points(ts.max_score).rjust(full_score_width),
                    " pts",
                    self.ANSI_RESET,
                )
                self.print(" " * 4)

            # Verdict
            self.print_fixed_width(
                self.get_verdict_color(ts.verdict),
                ts.verdict.value,
                self.ANSI_RESET,
                width=28,
            )

            if ts.worst_testcase and ts.verdict != EvaluationOutcome.ACCEPTED:
                self.print("@ ", ts.worst_testcase)
            self.println()

        # Print testsets/subtasks
        for r in results:
            print_testset(r)
        self.println()

        # Print overall
        self.println("Overall")
        print_testset(overall)

    def print_hash_diff(self, official_testcase_hashes, testcase_hashes):
        if testcase_hashes == official_testcase_hashes:
            self.println(self.ANSI_GREEN, "Hash matches!", self.ANSI_RESET)
            return

        tab = " " * 4
        # Hash mismatch
        self.println(self.ANSI_RED, "Hash mismatches:", self.ANSI_RESET)
        common_files = official_testcase_hashes.keys() & testcase_hashes.keys()
        for filename in sorted(common_files):
            if official_testcase_hashes[filename] != testcase_hashes[filename]:
                self.println(
                    tab,
                    f"{filename}: {official_testcase_hashes[filename]} (found {testcase_hashes[filename]})",
                )
        # Missing files
        missing_files = official_testcase_hashes.keys() - testcase_hashes.keys()
        if len(missing_files) > 0:
            self.println(self.ANSI_RED, "Missing files:", self.ANSI_RESET)
            for file in sorted(missing_files):
                self.println(tab, file)
        # Extra files
        extra_files = testcase_hashes.keys() - official_testcase_hashes.keys()
        if len(extra_files) > 0:
            self.println(self.ANSI_RED, "Extra files:", self.ANSI_RESET)
            for file in sorted(extra_files):
                self.println(tab, file)
