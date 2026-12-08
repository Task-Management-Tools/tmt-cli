import argparse
import pathlib
import os
import subprocess

from internal.cli import Command
from internal.formatting import Formatter
from internal.context import TMTContext, SandboxDirectory
from internal.outcomes import (
    CompilationResult,
    EvaluationOutcome,
    EvaluationResult,
    EvaluationStats,
    ExecutionOutcome,
    TestsetResult,
    eval_outcome_to_run_outcome,
)
import internal.recipe_parser as recipe_parser
from internal.steps.checker import get_checker_step_type
from internal.steps.solution import get_solution_step_type
from internal.steps.utils import CompilationJob, CompilationSlot


def is_apport_active():
    try:
        result = subprocess.run(
            ["systemctl", "is-active", "apport.service"],
            capture_output=True,
            text=True,
            check=False,
        )
        return result.stdout.strip() == "active"
    except FileNotFoundError:
        return False  # systemctl not available


class CommandInvokeSummary:
    def __init__(self):
        self.testcase_results: dict[str, EvaluationResult | None] = {}
        self.directory_error: bool = False
        self.compilation_result: dict[CompilationSlot, CompilationResult] = {}

    def is_compilation_error(self):
        def is_compilation_error(cresult: CompilationResult | None):
            return cresult is not None and not cresult

        return any(map(is_compilation_error, self.compilation_result.values()))

    def __bool__(self):
        if self.directory_error:
            return False

        if self.is_compilation_error():
            return False

        # TODO this should check for expected verdicts; right now only failures are checked against
        def predicate(result: EvaluationResult):
            return result.verdict not in [
                EvaluationOutcome.MANAGER_CRASHED,
                EvaluationOutcome.MANAGER_FAILED,
                EvaluationOutcome.MANAGER_TIMEOUT,
                EvaluationOutcome.CHECKER_CRASHED,
                EvaluationOutcome.CHECKER_FAILED,
                EvaluationOutcome.CHECKER_TIMEDOUT,
                EvaluationOutcome.INTERNAL_ERROR,
            ]

        return all(map(predicate, self.testcase_results.values()))

    def directory_fail(self):
        self.directory_error = True
        return self


def command_invoke(
    *,
    formatter: Formatter,
    context: TMTContext,
    show_reason: bool,
    testsets: list[str] | None = None,
    skip_testsets: list[str] | None = None,
    submission_files: list[str],
) -> CommandInvokeSummary:
    context.set_log_directory(context.path.logs_invocation)

    sandbox = SandboxDirectory(context.path.default_sandbox)
    sandbox.create()

    actual_files = [os.path.join(os.getcwd(), file) for file in submission_files]

    summary = CommandInvokeSummary()

    if not (
        os.path.exists(context.path.testcase_summary)
        and os.path.isfile(context.path.testcase_summary)
    ):
        formatter.println(
            formatter.ANSI_RED,
            "Testcase summary does not exist. Please generate the testcases first.",
            formatter.ANSI_RESET,
        )
        return summary.directory_fail()

    if testsets and skip_testsets:
        raise ValueError("`testsets` and `skip_testsets` cannot be used together.")

    selected_names = testsets or skip_testsets or []
    unknown_names = [n for n in selected_names if n not in context.recipe.testsets]
    if unknown_names:
        formatter.println(
            formatter.ANSI_RED,
            f"Testset does not exist: {', '.join(unknown_names)}",
            formatter.ANSI_RESET,
        )
        return summary.directory_fail()

    # `--testset` runs the testcases of the selected testsets and of every testset
    # they include, so that their scores can be computed. `--skip-testset` only
    # skips the selected testsets' own testcases, not those of the testsets they
    # include. `dependency` is already the fully flattened transitive closure of
    # the included testsets, so no further recursion is needed here.
    selected_testcases: set[str] = set()
    for name in selected_names:
        selected_testset = context.recipe.testsets[name]
        if testsets:
            included_testsets = selected_testset.dependency + [selected_testset]
        else:
            included_testsets = [selected_testset]
        for ts in included_testsets:
            selected_testcases.update(tc.name for tc in ts.testcases)

    def should_skip(codename: str) -> bool:
        if testsets:
            return codename not in selected_testcases
        return codename in selected_testcases

    skipped_testcases: set[str] = set()

    with open(context.path.testcase_summary, "rt") as testcases_summary:
        available_testcases = [line.strip() for line in testcases_summary.readlines()]
    unavailable_testcases = [
        testcase
        for testcase in context.recipe.get_all_test_names()
        if available_testcases.count(testcase) == 0
    ]

    assert pathlib.Path(context.path.testcase_summary).exists()

    # Make every steps first
    solution_step_type = get_solution_step_type(
        problem_type=context.config.problem_type,
        judge_convention=context.config.judge_convention,
    )
    solution_step = solution_step_type(
        context=context,
        sandbox=sandbox,
        is_generation=False,
        submission_files=actual_files,
    )

    checker_step_type = get_checker_step_type(
        problem_type=context.config.problem_type,
        judge_convention=context.config.judge_convention,
    )
    if checker_step_type is None:
        checker_step = None
    else:
        checker_step = checker_step_type(
            context=context, sandbox=sandbox, is_generation=False
        )
        checker_step.check_unused_checker(formatter)

    # TODO option to skip_checker:
    def compilation_jobs():
        yield from solution_step.compilation_jobs()
        if checker_step is not None:
            yield CompilationJob(
                CompilationSlot.CHECKER, checker_step.compile, checker_step.checker_name
            )

    for job in compilation_jobs():
        formatter.print(f"{job.slot.value.ljust(10)}  compile ")
        result = job.compile_fn()
        summary.compilation_result[job.slot] = result
        formatter.print_compile_result(result, name=job.display_file)
        if not result:
            return summary

    all_testcases = [
        test.name
        for testset in context.recipe.testsets.values()
        for test in testset.testcases
    ]
    with open(context.path.testcase_summary, "rt") as testcases_summary:
        available_testcases = [line.strip() for line in testcases_summary.readlines()]
    unavailable_testcases = [
        testcase
        for testcase in all_testcases
        if testcase is not None and available_testcases.count(testcase) == 0
    ]

    if len(unavailable_testcases):
        formatter.println(
            formatter.ANSI_YELLOW,
            "Warning: testcases ",
            ", ".join(unavailable_testcases),
            " were not available.",
            formatter.ANSI_RESET,
        )
    if is_apport_active():
        formatter.println(
            formatter.ANSI_YELLOW,
            "Warning: apport is active. Runtime error caused by signal might be treated as wall-clock limit exceeded due to apport crash collector delay.",
            formatter.ANSI_RESET,
        )

    codename_length = max(6, max(map(len, available_testcases), default=0)) + 2

    os.makedirs(context.path.logs_invocation, exist_ok=True)

    for codename in available_testcases:
        formatter.print(" " * 4)
        formatter.print_fixed_width(codename, width=codename_length)

        if should_skip(codename):
            skipped_testcases.add(codename)
            formatter.print("sol ")
            formatter.print_exec_result(ExecutionOutcome.SKIPPED)
            formatter.print("check ")
            formatter.print_fixed_width(
                "[", formatter.ANSI_GREY, "SKIP", formatter.ANSI_RESET, "]", width=8
            )
            formatter.println()
            continue

        formatter.print("sol ")
        solution_result = solution_step.run_solution(codename)

        formatter.print_exec_result(eval_outcome_to_run_outcome(solution_result))
        formatter.print_exec_details(solution_result, context=context)

        with open(
            os.path.join(context.path.logs_invocation, f"{codename}.sol.log"), "w+"
        ) as f:
            f.write(solution_result.reason)

        # TODO option to skip_checker
        evaluation_result: EvaluationResult
        if checker_step is not None:
            formatter.print("check ")
            assert isinstance(solution_result, EvaluationStats)
            evaluation_result = checker_step.run_checker(solution_result, codename)
        else:
            evaluation_result = solution_result

        formatter.print_checker_status(evaluation_result)
        formatter.print_testcase_verdict(
            evaluation_result, context=context, print_reason=show_reason
        )
        formatter.println()

        summary.testcase_results[codename] = evaluation_result

    testset_results: dict[str, TestsetResult] = {}

    def init_result(testset: recipe_parser.Testset | recipe_parser.Subtask):
        if isinstance(testset, recipe_parser.Subtask):
            return TestsetResult(testset_name=testset.name, max_score=testset.score)
        else:
            return TestsetResult(testset_name=testset.name, max_score=None)

    overall = TestsetResult(testset_name="", max_score=None)

    # Process without dependencies
    for ts in context.recipe.testsets.values():
        ts_res = init_result(ts)
        for testcases in ts.testcases:
            if testcases.name in summary.testcase_results:
                ts_res.combine(summary.testcase_results[testcases.name])
            elif testcases.name in skipped_testcases:
                ts_res.skipped_testcases += 1
            else:
                ts_res.expected_testcases += 1
        testset_results[ts.name] = ts_res
        overall.combine(ts_res)

    # Include the dependencies, after overall is computed
    for ts in reversed(context.recipe.testsets.values()):
        ts_res = init_result(ts)
        for dep_ts in ts.dependency:
            ts_res.combine(testset_results[dep_ts.name])
        ts_res.combine(testset_results[ts.name])
        testset_results[ts.name] = ts_res

    display_testsets: list[TestsetResult] = []
    for ts in context.recipe.testsets.values():
        if isinstance(ts, recipe_parser.Subtask):
            display_testsets.append(testset_results[ts.name])
        elif context.config.judge_convention.display_testsets:
            display_testsets.append(testset_results[ts.name])

    # Actually compute overall score according to summary rule
    # TODO: in TIOJ, this should apply the custom summary
    overall.score = overall.max_score = 0

    for r in display_testsets:
        if not r.num_testcases:
            r.score = 0.0
        if r.max_score is not None:
            # TODO: support CMS "Sum" Scoring type?
            r.score *= r.max_score
            overall.max_score += r.max_score
            overall.score += r.score

    formatter.println()
    formatter.print_testset_summary(display_testsets, overall, context)

    return summary


class InvokeCommand(Command):
    name = "invoke"
    help = "Invoke a solution."

    def add_arguments(self, parser: argparse.ArgumentParser) -> None:
        parser.add_argument("-r", "--show-reason", action="store_true")
        selection = parser.add_mutually_exclusive_group()
        selection.add_argument(
            "-t",
            "--testset",
            action="append",
            dest="testsets",
            metavar="TESTSET",
            help="Only run testcases in this testset (and any testset it includes, transitively). "
            "Others are shown as SKIP. Can be given multiple times.",
        )
        selection.add_argument(
            "--skip-testset",
            action="append",
            dest="skip_testsets",
            metavar="TESTSET",
            help="Skip the testcases of this testset itself (not of the testsets it includes), "
            "and run the others. Can be given multiple times.",
        )
        parser.add_argument("submission_files", nargs="*")

    def run(
        self, formatter: Formatter, context: TMTContext, args: argparse.Namespace
    ) -> bool:
        summary = command_invoke(
            formatter=formatter,
            context=context,
            show_reason=args.show_reason,
            testsets=args.testsets,
            skip_testsets=args.skip_testsets,
            submission_files=args.submission_files,
        )
        return bool(summary)
