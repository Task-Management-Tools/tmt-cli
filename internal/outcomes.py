import os

from enum import Enum, unique
from dataclasses import dataclass, field

from internal.process import ProcessStats


@unique
class EvaluationOutcome(Enum):
    # The submission has run successfully.
    RUN_SUCCESS = "Solution ran successfully"

    # The submission has run successfully and is correct.
    ACCEPTED = "Correct"

    # The submission has run successfully and is partially correct.
    PARTIAL = "Partially Correct"

    # The submission has run successfully but is not correct (typical sense of WA).
    WRONG = "Wrong Answer"

    # CMS no-output: not producing the required file
    NO_FILE = "No Output File Found"

    # DOMJudge no-output (incorrect and not producing output)
    NO_OUTPUT = "No Output"

    # classic TLE
    TIMEOUT = "Time Limit Exceeded"

    # This is wall-clock exceeded TLE; DOMJudge, CMS, and Codeforces all supports this result.
    TIMEOUT_WALL = "Wall Clock Limit Exceeded"

    # Output limit exceeded. Since DOMJudge actually detects output limit by truncating the stream
    # instead of TIOJ-style signal detection, we will need separate verdicts.
    OUTPUT_LIMIT = "Output Limit Exceeded"

    # Runtime error caused by signal SIGXFSZ. TIOJ treat this as OLE.
    RUNERROR_OUTPUT = "Runtime Error (output)"

    # Runtime error caused by signal (FPE, SEGV, etc.) except SIGXFSZ.
    RUNERROR_SIGNAL = "Runtime Error (signaled)"

    # Runtime error caused by memory limit exceeded; this verdict only exists since we support MLE detection without cgroup.
    RUNERROR_MEMORY = "Runtime Error (memory)"

    # Runtime error caused by non-zero exitcode.
    RUNERROR_EXITCODE = "Runtime Error (exitcode)"

    # Manager/Interactor crashed.
    MANAGER_CRASHED = "Judge Error: Manager Crashed"

    # Manager/Interactor failed (did not meet the requirement of a manager/interactor).
    MANAGER_FAILED = "Judge Error: Manager Failed"

    # Manager/Interactor timed out.
    MANAGER_TIMEOUT = "Judge Error: Manager Timed-out"

    # Checker crashed.
    CHECKER_CRASHED = "Judge Error: Checker Crashed"

    # Checker failed (checker did not meet the requirement of a checker).
    CHECKER_FAILED = "Judge Error: Checker Failed"

    # Checker timed-out.
    CHECKER_TIMEDOUT = "Judge Error: Checker Timed-out"

    # Internal error.
    INTERNAL_ERROR = "Internal Error"


class EvaluationOutcomeGroup(Enum):
    ACCEPTED = ("Accepted", [EvaluationOutcome.ACCEPTED])
    PARTIAL = ("Partially Correct", [EvaluationOutcome.PARTIAL])
    WRONG_ANSWER = (
        "Wrong Answer",
        [
            EvaluationOutcome.WRONG,
            EvaluationOutcome.NO_FILE,
            EvaluationOutcome.NO_OUTPUT,
        ],
    )
    TIMEOUT = (
        "Time Limit Exceeded",
        [EvaluationOutcome.TIMEOUT, EvaluationOutcome.TIMEOUT_WALL],
    )
    RUNTIME_ERROR = (
        "Runtime Error",
        [
            EvaluationOutcome.RUNERROR_SIGNAL,
            EvaluationOutcome.RUNERROR_EXITCODE,
            EvaluationOutcome.RUNERROR_MEMORY,
        ],
    )
    JUDGE_ERROR = (
        "Judge Error",
        [
            EvaluationOutcome.MANAGER_CRASHED,
            EvaluationOutcome.MANAGER_FAILED,
            EvaluationOutcome.MANAGER_TIMEOUT,
            EvaluationOutcome.CHECKER_CRASHED,
            EvaluationOutcome.CHECKER_FAILED,
            EvaluationOutcome.CHECKER_TIMEDOUT,
            EvaluationOutcome.INTERNAL_ERROR,
        ],
    )
    OUTPUT_LIMIT = (
        "Output Limit Exceeded",
        [
            EvaluationOutcome.RUNERROR_OUTPUT,
            EvaluationOutcome.OUTPUT_LIMIT,
        ],
    )
    UNKNOWN = ("Unknown", [])

    def __init__(self, fullname: str, outcome_list: list[EvaluationOutcome]) -> None:
        self.fullname = fullname
        self.outcome_list: list[EvaluationOutcome] = outcome_list

    def __contains__(self, value: object) -> bool:
        return value in self.outcome_list

    @classmethod
    def from_evaluation_outcome(
        cls, outcome: EvaluationOutcome
    ) -> "EvaluationOutcomeGroup":
        for group in list(EvaluationOutcomeGroup):
            if outcome in group:
                return group
        return EvaluationOutcomeGroup.UNKNOWN


@dataclass
class EvaluationStats:
    codename: str
    run_stats: ProcessStats
    verdict: EvaluationOutcome
    reason: str = ""
    output_file: str | None = None
    submission_file: str | None = None


@dataclass
class EvaluationResult:
    codename: str
    run_stats: ProcessStats
    score: float
    verdict: EvaluationOutcome
    override_verdict_display: str | None = None
    reason: str = ""
    output_file: str | None = None
    checker_ran: bool | None = None

    @property
    def feedback(self) -> str:
        return self.override_verdict_display or self.verdict.value


class CompilationOutcome(Enum):
    # The compilation finished successfully.
    SUCCESS = "Compilation success"
    # The compilation failed because of non-zero exit code.
    FAILED = "Compilation failed"
    # The compilation timed-out.
    TIMEDOUT = "Compilation timed-out"
    # The compilation was not needed or skipped.
    SKIPPED = "Compilation skipped"


@dataclass
class CompilationResult:
    verdict: CompilationOutcome
    standard_output: str = ""
    standard_error: str = ""
    exit_status: int = 0

    def __bool__(self):
        return self.verdict in [
            CompilationOutcome.SUCCESS,
            CompilationOutcome.SKIPPED,
        ]

    def dump_to_logs(self, log_directory: str, job_name: str):
        with open(os.path.join(log_directory, job_name + ".compile.out"), "w+") as f:
            f.write(self.standard_output)
        with open(os.path.join(log_directory, job_name + ".compile.err"), "w+") as f:
            f.write(self.standard_error)


@dataclass
class SingleCompilationResult(CompilationResult):
    produced_file: str | None = None


class ExecutionOutcome(Enum):
    # The execution has not been run yet.
    UNKNOWN = "(unknown)"
    # The execution finished successfully.
    SUCCESS = "Execution success"
    # The execution crashed.
    CRASHED = "Execution crashed"
    # The execution crashed.
    FAILED = "Execution failed"
    # The execution timed-out.
    TIMEDOUT = "Execution timed-out"
    # The execution was not needed or skipped (most likely because the previous one is skipped).
    SKIPPED = "Execution skipped"
    # The execution was not needed or skipped; however, it is because it is not needed instead of dependency failed.
    SKIPPED_SUCCESS = "Execution success (but skipped)"


@dataclass
class GenerationResult:
    input_generation: ExecutionOutcome = ExecutionOutcome.UNKNOWN
    input_validation: ExecutionOutcome = ExecutionOutcome.UNKNOWN
    output_generation: ExecutionOutcome = ExecutionOutcome.UNKNOWN
    output_validation: ExecutionOutcome = ExecutionOutcome.UNKNOWN

    is_output_forced: bool = False

    reason: str = ""

    def __bool__(self):
        for outcome in [
            self.input_generation,
            self.input_validation,
            self.output_generation,
            self.output_validation,
        ]:
            if outcome not in [
                ExecutionOutcome.SUCCESS,
                ExecutionOutcome.SKIPPED_SUCCESS,
            ]:
                return False
        return True


def eval_outcome_to_run_outcome(
    eval_res: EvaluationStats | EvaluationResult,
) -> ExecutionOutcome:
    """
    Maps EvaluationResult to ExecutionOutcome, when whether output is correct is not relavant here.
    (For example, when generating answer files.)
    """

    group_accepted = [
        EvaluationOutcome.RUN_SUCCESS,
        EvaluationOutcome.ACCEPTED,
        EvaluationOutcome.PARTIAL,
        EvaluationOutcome.WRONG,
        EvaluationOutcome.NO_FILE,
        EvaluationOutcome.NO_OUTPUT,
    ]
    group_timeout = [EvaluationOutcome.TIMEOUT, EvaluationOutcome.TIMEOUT_WALL]
    group_runtime_error = [
        EvaluationOutcome.RUNERROR_OUTPUT,
        EvaluationOutcome.RUNERROR_SIGNAL,
        EvaluationOutcome.RUNERROR_EXITCODE,
        EvaluationOutcome.RUNERROR_MEMORY,
    ]
    group_judge_error = [
        EvaluationOutcome.MANAGER_CRASHED,
        EvaluationOutcome.MANAGER_FAILED,
        EvaluationOutcome.MANAGER_TIMEOUT,
        EvaluationOutcome.CHECKER_CRASHED,
        EvaluationOutcome.CHECKER_FAILED,
        EvaluationOutcome.CHECKER_TIMEDOUT,
        EvaluationOutcome.INTERNAL_ERROR,
    ]

    if eval_res.verdict in group_accepted:
        return ExecutionOutcome.SUCCESS
    elif eval_res.verdict in group_timeout:
        return ExecutionOutcome.TIMEDOUT
    elif eval_res.verdict in group_runtime_error:
        return ExecutionOutcome.CRASHED
    elif eval_res.verdict in group_judge_error:
        return ExecutionOutcome.FAILED
    else:
        raise ValueError(
            f"Unexpected verdict when converting {eval_res.verdict} to execution outcome."
        )


def eval_outcome_to_grade_outcome(eval_res: EvaluationResult) -> ExecutionOutcome:
    """
    Maps EvaluationResult to ExecutionOutcome, where the result should be accepted.
    (For example, when generating answer files and running checker.)
    """

    group_accepted = [EvaluationOutcome.ACCEPTED]
    group_failed = [
        EvaluationOutcome.RUN_SUCCESS,
        EvaluationOutcome.PARTIAL,
        EvaluationOutcome.WRONG,
        EvaluationOutcome.NO_FILE,
        EvaluationOutcome.NO_OUTPUT,
        EvaluationOutcome.TIMEOUT,
        EvaluationOutcome.TIMEOUT_WALL,
        EvaluationOutcome.OUTPUT_LIMIT,
        EvaluationOutcome.RUNERROR_OUTPUT,
        EvaluationOutcome.RUNERROR_SIGNAL,
        EvaluationOutcome.RUNERROR_EXITCODE,
        EvaluationOutcome.RUNERROR_MEMORY,
    ]
    group_judge_error = [
        EvaluationOutcome.MANAGER_CRASHED,
        EvaluationOutcome.MANAGER_FAILED,
        EvaluationOutcome.MANAGER_TIMEOUT,
        EvaluationOutcome.CHECKER_CRASHED,
        EvaluationOutcome.CHECKER_FAILED,
        EvaluationOutcome.CHECKER_TIMEDOUT,
        EvaluationOutcome.INTERNAL_ERROR,
    ]

    if eval_res.verdict in group_accepted:
        return ExecutionOutcome.SUCCESS
    elif eval_res.verdict in group_failed:
        return ExecutionOutcome.FAILED
    elif eval_res.verdict in group_judge_error:
        return ExecutionOutcome.FAILED
    else:
        raise ValueError(
            f"Unexpected verdict when converting {eval_res.verdict} to execution outcome."
        )


@dataclass
class TestsetResult:
    testset_name: str

    max_score: float | None
    score: float = float("inf")
    verdict: EvaluationOutcome = EvaluationOutcome.RUN_SUCCESS
    all_verdicts: set[EvaluationOutcome] = field(default_factory=set)

    worst_testcase: str = None
    num_testcases: int = 0
    expected_testcases: int = 0

    max_cpu_time_sec: float = 0.0
    is_timer_triggered: bool = False

    max_memory_kib: int = -1
    max_memory_upper_bound_kib: int = 0

    def combine(self, other: "EvaluationResult | TestsetResult"):
        if isinstance(other, EvaluationResult):
            stat = other.run_stats
            self.max_cpu_time_sec, self.is_timer_triggered = max(
                (self.max_cpu_time_sec, self.is_timer_triggered),
                (stat.cpu_time_sec, stat.timer_triggered),
            )
            if other.score < self.score or (
                other.score == self.score
                and self.verdict is EvaluationOutcome.ACCEPTED
                and other.verdict is not EvaluationOutcome.ACCEPTED
            ):
                self.worst_testcase = other.codename
                self.score = other.score
                self.verdict = other.verdict
            self.all_verdicts.add(other.verdict)
            self.num_testcases += 1
            self.expected_testcases += 1
            self.max_memory_kib = max(self.max_memory_kib, stat.max_memory_kib)
            self.max_memory_upper_bound_kib = max(
                self.max_memory_upper_bound_kib, stat.max_memory_upper_bound_kib
            )

        elif isinstance(other, TestsetResult):
            self.max_cpu_time_sec, self.is_timer_triggered = max(
                (self.max_cpu_time_sec, self.is_timer_triggered),
                (other.max_cpu_time_sec, other.is_timer_triggered),
            )
            if other.score < self.score or (
                other.score == self.score
                and self.verdict is EvaluationOutcome.ACCEPTED
                and other.verdict is not EvaluationOutcome.ACCEPTED
            ):
                self.worst_testcase = other.worst_testcase
                self.score = other.score
                self.verdict = other.verdict
            self.all_verdicts = self.all_verdicts | other.all_verdicts
            self.num_testcases += other.num_testcases
            self.expected_testcases += other.expected_testcases
            self.max_memory_kib = max(self.max_memory_kib, other.max_memory_kib)
            self.max_memory_upper_bound_kib = max(
                self.max_memory_upper_bound_kib, other.max_memory_upper_bound_kib
            )
