"""Tests for `tmt invoke --testset` / `--skip-testset`.

The problem `cms-subtask` has these subtasks (`->` means `@include`):

    sample, subtask1, subtask2 -> sample, subtask3, subtask4,
    full -> subtask1, subtask2, subtask4
"""

import pathlib
import shutil

import pytest

import tmt
from internal.commands.clean import command_clean
from internal.commands.gen import command_gen
from internal.commands.invoke import command_invoke
from internal.context import TMTContext
from internal.formatting import PlainFormatter

SCRIPT_DIR = pathlib.Path(__file__).parent.parent.resolve()
PROBLEM_DIR = pathlib.Path(__file__).parent.resolve() / "problems/batch/cms-subtask"
SOLUTION = "model-solution.py"

TESTCASES = {
    "sample": {"1-sample-1"},
    "subtask1": {"2-subtask1-1", "2-subtask1-2"},
    "subtask2": {"3-subtask2-1", "3-subtask2-2", "3-subtask2-3"},
    "subtask3": {"4-subtask3-1", "4-subtask3-2"},
    "subtask4": {"5-subtask4-1", "5-subtask4-2"},
    "full": {"6-full-1", "6-full-2"},
}
ALL_TESTCASES = set().union(*TESTCASES.values())


def cases_of(*names: str) -> set[str]:
    return set().union(*(TESTCASES[name] for name in names))


@pytest.fixture(scope="module")
def context(tmp_path_factory: pytest.TempPathFactory) -> TMTContext:
    # Work on a copy: generating testcases rewrites the tracked `testcases/hash.json`.
    problem_dir = tmp_path_factory.mktemp("invoke-testset") / "cms-subtask"
    shutil.copytree(PROBLEM_DIR, problem_dir)

    context = TMTContext(str(problem_dir), str(SCRIPT_DIR))
    context.config.trusted_step_time_limit_sec = 1.0
    formatter = PlainFormatter()
    command_clean(formatter=formatter, context=context, skip_confirm=True)
    command_gen(
        formatter=formatter, context=context, verify_hash=False, show_reason=False
    )
    return context


def parse_summary(output: str) -> tuple[set[str], bool]:
    """Return the names of the subtasks shown as SKIP, and whether the overall
    result is shown as SKIP, from the summary that `command_invoke` prints."""
    lines = output.splitlines()
    start = lines.index("Subtask summary") + 1
    end = lines.index("", start)
    skipped_subtasks = {
        line.split()[0] for line in lines[start:end] if line.endswith("[SKIP]")
    }
    overall_line = lines[lines.index("Overall") + 1]
    return skipped_subtasks, overall_line.endswith("[SKIP]")


# fmt: off
@pytest.mark.parametrize(
    "testsets, skip_testsets, expected_run, expected_skipped_subtasks",
    [
        (None, None, ALL_TESTCASES, set()),
        # The testcases of the included testsets are run too.
        (["subtask2"], None, cases_of("sample", "subtask2"),
         {"subtask1", "subtask3", "subtask4", "full"}),
        (["subtask1", "subtask3"], None, cases_of("subtask1", "subtask3"),
         {"sample", "subtask2", "subtask4", "full"}),
        # `sample` is included transitively through `subtask2`.
        (["full"], None, ALL_TESTCASES - cases_of("subtask3"),
         {"subtask3"}),
        # Only the testcases of the testset itself are skipped, not those of the
        # testsets it includes; the subtasks including it are shown as SKIP.
        (None, ["subtask2"], ALL_TESTCASES - cases_of("subtask2"),
         {"subtask2", "full"}),
        (None, ["sample"], ALL_TESTCASES - cases_of("sample"),
         {"sample", "subtask2", "full"}),
        (None, ["subtask2", "subtask4"], ALL_TESTCASES - cases_of("subtask2", "subtask4"),
         {"subtask2", "subtask4", "full"}),
    ],
    ids=[
        "no-option",
        "-t subtask2",
        "-t subtask1 -t subtask3",
        "-t full",
        "--skip-testset subtask2",
        "--skip-testset sample",
        "--skip-testset subtask2 --skip-testset subtask4",
    ],
)
# fmt: on
def test_invoke_testset(
    context: TMTContext,
    capsys: pytest.CaptureFixture[str],
    testsets: list[str] | None,
    skip_testsets: list[str] | None,
    expected_run: set[str],
    expected_skipped_subtasks: set[str],
):
    capsys.readouterr()
    summary = command_invoke(
        formatter=PlainFormatter(),
        context=context,
        show_reason=False,
        testsets=testsets,
        skip_testsets=skip_testsets,
        submission_files=[str(PROBLEM_DIR / "solutions" / SOLUTION)],
    )

    assert summary
    assert set(summary.testcase_results) == expected_run

    skipped_subtasks, overall_skipped = parse_summary(capsys.readouterr().out)
    assert skipped_subtasks == expected_skipped_subtasks
    assert overall_skipped == bool(expected_skipped_subtasks)


def test_invoke_unknown_testset(
    context: TMTContext, capsys: pytest.CaptureFixture[str]
):
    capsys.readouterr()
    summary = command_invoke(
        formatter=PlainFormatter(),
        context=context,
        show_reason=False,
        testsets=["subtask1", "nope", "bad"],
        submission_files=[str(PROBLEM_DIR / "solutions" / SOLUTION)],
    )

    assert not summary
    assert summary.testcase_results == {}
    assert "Testset does not exist: nope, bad" in capsys.readouterr().out


def test_invoke_testset_and_skip_testset_together(context: TMTContext):
    with pytest.raises(ValueError):
        command_invoke(
            formatter=PlainFormatter(),
            context=context,
            show_reason=False,
            testsets=["subtask1"],
            skip_testsets=["subtask2"],
            submission_files=[str(PROBLEM_DIR / "solutions" / SOLUTION)],
        )


def test_cli_testset_options():
    parser = tmt.build_parser()

    args = parser.parse_args(["invoke", "-t", "a", "--testset", "b", "sol.cpp"])
    assert args.testsets == ["a", "b"]
    assert args.skip_testsets is None
    assert args.submission_files == ["sol.cpp"]

    args = parser.parse_args(["invoke", "--skip-testset", "a", "--skip-testset", "b"])
    assert args.testsets is None
    assert args.skip_testsets == ["a", "b"]

    with pytest.raises(SystemExit):
        parser.parse_args(["invoke", "-t", "a", "--skip-testset", "b"])
