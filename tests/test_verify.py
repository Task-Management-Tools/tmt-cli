import json
import os
import pathlib
import shutil
import subprocess
import sys
import pytest

from internal.context import TMTContext
from internal.formatting.terminal import TerminalFormatter
from internal.commands.clean import command_clean
from internal.commands.gen import command_gen
from internal.commands.verify import (
    command_verify,
    command_verify_config,
    command_verify_hash,
    command_verify_verdicts,
)
from internal.verify import TMTVerifyIssueType


@pytest.mark.parametrize(
    "problem_path, expected_error_count, expected_warning_count",
    [
        ("problems/verify", 1, 0),
    ],
)
def test_verify_config(
    problem_path: str,
    expected_error_count: int,
    expected_warning_count: int,
):
    script_dir = pathlib.Path(__file__).parent.parent.resolve()
    problem_dir = pathlib.Path(__file__).parent.resolve() / problem_path
    formatter = TerminalFormatter()
    context = TMTContext(str(problem_dir), str(script_dir))

    # Force shorter trusted step time to speed up unit test
    context.config.trusted_step_time_limit_sec = 1.0

    command_clean(formatter=formatter, context=context, skip_confirm=True)
    command_gen(
        formatter=formatter, context=context, verify_hash=False, show_reason=False
    )

    issues = command_verify_config(
        print_issues=False, formatter=formatter, context=context
    )

    error_count = sum(1 for issue in issues if issue.type == TMTVerifyIssueType.ERROR)
    warning_count = sum(
        1 for issue in issues if issue.type == TMTVerifyIssueType.WARNING
    )

    assert error_count == expected_error_count, (
        f"Expected {expected_error_count} errors, found {error_count}: {[i.message for i in issues if i.type == TMTVerifyIssueType.ERROR]}"
    )
    assert warning_count == expected_warning_count, (
        f"Expected {expected_warning_count} warnings, found {warning_count}: {[i.message for i in issues if i.type == TMTVerifyIssueType.WARNING]}"
    )


@pytest.mark.parametrize(
    "problem_path, expected_error_count, expected_warning_count",
    [
        ("problems/verify", 4, 1),
    ],
)
def test_verify_verdicts(
    problem_path: str,
    expected_error_count: int,
    expected_warning_count: int,
):
    script_dir = pathlib.Path(__file__).parent.parent.resolve()
    problem_dir = pathlib.Path(__file__).parent.resolve() / problem_path
    formatter = TerminalFormatter()
    context = TMTContext(str(problem_dir), str(script_dir))

    # Force shorter trusted step time to speed up unit test
    context.config.trusted_step_time_limit_sec = 1.0

    command_clean(formatter=formatter, context=context, skip_confirm=True)
    command_gen(
        formatter=formatter, context=context, verify_hash=False, show_reason=False
    )

    issues = command_verify_verdicts(
        solution_filename=None, print_issues=False, formatter=formatter, context=context
    )

    error_count = sum(1 for issue in issues if issue.type == TMTVerifyIssueType.ERROR)
    warning_count = sum(
        1 for issue in issues if issue.type == TMTVerifyIssueType.WARNING
    )

    assert error_count == expected_error_count, (
        f"Expected {expected_error_count} errors, found {error_count}: {[i.message for i in issues if i.type == TMTVerifyIssueType.ERROR]}"
    )
    assert warning_count == expected_warning_count, (
        f"Expected {expected_warning_count} warnings, found {warning_count}: {[i.message for i in issues if i.type == TMTVerifyIssueType.WARNING]}"
    )


@pytest.mark.parametrize(
    "problem_path, solution_filename, expected_error_count, expected_warning_count",
    [
        ("problems/verify", "model-solution.cpp", 0, 0),
        ("problems/verify", "correct-verdict.cpp", 0, 0),
        ("problems/verify", "incorrect-verdict.cpp", 4, 0),
        ("problems/verify", "what-is-this-file.cpp", 1, 0),
    ],
)
def test_verify_verdicts_single(
    problem_path: str,
    solution_filename: str,
    expected_error_count: int,
    expected_warning_count: int,
):
    script_dir = pathlib.Path(__file__).parent.parent.resolve()
    problem_dir = pathlib.Path(__file__).parent.resolve() / problem_path
    formatter = TerminalFormatter()
    context = TMTContext(str(problem_dir), str(script_dir))

    # Force shorter trusted step time to speed up unit test
    context.config.trusted_step_time_limit_sec = 1.0

    command_clean(formatter=formatter, context=context, skip_confirm=True)
    command_gen(
        formatter=formatter, context=context, verify_hash=False, show_reason=False
    )

    issues = command_verify_verdicts(
        solution_filename=solution_filename,
        print_issues=False,
        formatter=formatter,
        context=context,
    )

    error_count = sum(1 for issue in issues if issue.type == TMTVerifyIssueType.ERROR)
    warning_count = sum(
        1 for issue in issues if issue.type == TMTVerifyIssueType.WARNING
    )

    assert error_count == expected_error_count, (
        f"Expected {expected_error_count} errors, found {error_count}: {[i.message for i in issues if i.type == TMTVerifyIssueType.ERROR]}"
    )
    assert warning_count == expected_warning_count, (
        f"Expected {expected_warning_count} warnings, found {warning_count}: {[i.message for i in issues if i.type == TMTVerifyIssueType.WARNING]}"
    )


def _copy_temp_problem(
    tmp_path: pathlib.Path, problem_rel_path: str = "problems/batch/cms-whitediff"
) -> TMTContext:
    script_dir = pathlib.Path(__file__).parent.parent.resolve()
    src_dir = pathlib.Path(__file__).parent.resolve() / problem_rel_path
    dst_dir = tmp_path / "problem"
    shutil.copytree(src_dir, dst_dir)
    context = TMTContext(str(dst_dir), str(script_dir))
    context.config.trusted_step_time_limit_sec = 1.0
    return context


@pytest.fixture(scope="module")
def _generated_problem_template(
    tmp_path_factory: pytest.TempPathFactory,
) -> pathlib.Path:
    template_root = tmp_path_factory.mktemp("verify_hash_template")
    formatter = TerminalFormatter()
    context = _copy_temp_problem(template_root)
    command_clean(formatter=formatter, context=context, skip_confirm=True)
    command_gen(
        formatter=formatter, context=context, verify_hash=False, show_reason=False
    )
    return pathlib.Path(context.path.problem_dir)


@pytest.fixture
def generated_problem(
    tmp_path: pathlib.Path, _generated_problem_template: pathlib.Path
) -> TMTContext:
    script_dir = pathlib.Path(__file__).parent.parent.resolve()
    dst_dir = tmp_path / "problem"
    shutil.copytree(_generated_problem_template, dst_dir)
    context = TMTContext(str(dst_dir), str(script_dir))
    context.config.trusted_step_time_limit_sec = 1.0
    return context


def test_verify_hash_passes_for_freshly_generated_testcases(
    generated_problem: TMTContext,
):
    issues = command_verify_hash(
        print_issues=False,
        formatter=TerminalFormatter(),
        context=generated_problem,
    )
    assert issues == []


def test_verify_hash_passes_for_no_testdata_problem(tmp_path: pathlib.Path):
    formatter = TerminalFormatter()
    context = _copy_temp_problem(tmp_path, "problems/batch/no-testdata")
    command_clean(formatter=formatter, context=context, skip_confirm=True)
    command_gen(
        formatter=formatter, context=context, verify_hash=False, show_reason=False
    )

    issues = command_verify_hash(
        print_issues=False, formatter=formatter, context=context
    )
    assert issues == []


def test_verify_hash_reports_error_when_hash_json_missing(
    generated_problem: TMTContext,
):
    os.unlink(generated_problem.path.testcases_hashes)

    issues = command_verify_hash(
        print_issues=False,
        formatter=TerminalFormatter(),
        context=generated_problem,
    )

    assert len(issues) == 1
    assert issues[0].code == "invalid_hash_file"
    assert issues[0].type == TMTVerifyIssueType.ERROR
    assert issues[0].related_file == generated_problem.path.testcases_hashes


@pytest.mark.parametrize(
    "content",
    [
        pytest.param("{invalid json", id="malformed_json"),
        pytest.param('["not", "an", "object"]', id="non_object_json"),
    ],
)
def test_verify_hash_reports_error_when_hash_json_invalid(
    generated_problem: TMTContext, content: str
):
    with open(generated_problem.path.testcases_hashes, "wt") as f:
        f.write(content)

    issues = command_verify_hash(
        print_issues=False,
        formatter=TerminalFormatter(),
        context=generated_problem,
    )

    assert len(issues) == 1
    assert issues[0].code == "invalid_hash_file"
    assert issues[0].type == TMTVerifyIssueType.ERROR
    assert issues[0].related_file == generated_problem.path.testcases_hashes


def test_verify_hash_reports_error_when_hash_json_missing_recipe_key(
    generated_problem: TMTContext,
):
    with open(generated_problem.path.testcases_hashes, "r") as f:
        data = json.load(f)
    data.pop("1-full-1.in")
    with open(generated_problem.path.testcases_hashes, "w") as f:
        json.dump(data, f)

    issues = command_verify_hash(
        print_issues=False,
        formatter=TerminalFormatter(),
        context=generated_problem,
    )

    assert len(issues) == 1
    assert issues[0].code == "invalid_hash_file"
    assert issues[0].type == TMTVerifyIssueType.ERROR
    assert issues[0].related_file == generated_problem.path.testcases_hashes


def test_verify_hash_reports_error_when_hash_json_has_extra_key(
    generated_problem: TMTContext,
):
    with open(generated_problem.path.testcases_hashes, "r") as f:
        data = json.load(f)
    data["9-removed-1.in"] = "0" * 64
    with open(generated_problem.path.testcases_hashes, "w") as f:
        json.dump(data, f)

    issues = command_verify_hash(
        print_issues=False,
        formatter=TerminalFormatter(),
        context=generated_problem,
    )

    assert len(issues) == 1
    assert issues[0].code == "invalid_hash_file"
    assert issues[0].type == TMTVerifyIssueType.ERROR
    assert issues[0].related_file == generated_problem.path.testcases_hashes


def test_verify_hash_reports_error_when_summary_missing(
    generated_problem: TMTContext,
):
    os.unlink(generated_problem.path.testcase_summary)

    issues = command_verify_hash(
        print_issues=False,
        formatter=TerminalFormatter(),
        context=generated_problem,
    )

    assert len(issues) == 1
    assert issues[0].code == "invalid_summary"
    assert issues[0].type == TMTVerifyIssueType.ERROR
    assert issues[0].related_file == generated_problem.path.testcase_summary


def test_verify_hash_reports_error_when_summary_stale(
    generated_problem: TMTContext,
):
    with open(generated_problem.path.testcase_summary, "wt") as f:
        f.write("wrong-testcase\n")

    issues = command_verify_hash(
        print_issues=False,
        formatter=TerminalFormatter(),
        context=generated_problem,
    )

    assert len(issues) == 1
    assert issues[0].code == "invalid_summary"
    assert issues[0].type == TMTVerifyIssueType.ERROR
    assert issues[0].related_file == generated_problem.path.testcase_summary


def test_verify_hash_reports_error_when_testcase_modified(
    generated_problem: TMTContext,
):
    sample_input = os.path.join(generated_problem.path.testcases, "1-full-1.in")
    with open(sample_input, "ab") as f:
        f.write(b"\nchanged\n")

    issues = command_verify_hash(
        print_issues=False,
        formatter=TerminalFormatter(),
        context=generated_problem,
    )

    assert len(issues) == 1
    assert issues[0].code == "hash_mismatch"
    assert issues[0].type == TMTVerifyIssueType.ERROR
    assert issues[0].related_file == sample_input


def test_verify_hash_reports_error_when_testcase_missing(
    generated_problem: TMTContext,
):
    sample_input = os.path.join(generated_problem.path.testcases, "1-full-1.in")
    os.unlink(sample_input)

    issues = command_verify_hash(
        print_issues=False,
        formatter=TerminalFormatter(),
        context=generated_problem,
    )

    assert len(issues) == 1
    assert issues[0].code == "hash_mismatch"
    assert issues[0].type == TMTVerifyIssueType.ERROR
    assert issues[0].related_file == sample_input


def test_verify_hash_reports_error_when_extra_file_present(
    generated_problem: TMTContext,
):
    stale_file = os.path.join(generated_problem.path.testcases, "stale.in")
    with open(stale_file, "wt") as f:
        f.write("stale\n")

    issues = command_verify_hash(
        print_issues=False,
        formatter=TerminalFormatter(),
        context=generated_problem,
    )

    assert len(issues) == 1
    assert issues[0].code == "hash_mismatch"
    assert issues[0].type == TMTVerifyIssueType.ERROR
    assert issues[0].related_file == stale_file


def test_verify_hash_collects_all_issues(generated_problem: TMTContext):
    os.unlink(generated_problem.path.testcase_summary)
    sample_input = os.path.join(generated_problem.path.testcases, "1-full-1.in")
    with open(sample_input, "ab") as f:
        f.write(b"\nchanged\n")

    issues = command_verify_hash(
        print_issues=False,
        formatter=TerminalFormatter(),
        context=generated_problem,
    )

    assert {(issue.code, issue.related_file) for issue in issues} == {
        ("invalid_summary", generated_problem.path.testcase_summary),
        ("hash_mismatch", sample_input),
    }


def test_verify_hash_cli_exit_code(generated_problem: TMTContext):
    tmt_py = pathlib.Path(__file__).parent.parent.resolve() / "tmt.py"

    ok_proc = subprocess.run(
        [sys.executable, str(tmt_py), "verify", "hash"],
        cwd=generated_problem.path.problem_dir,
        capture_output=True,
        text=True,
    )
    assert ok_proc.returncode == 0

    sample_input = os.path.join(generated_problem.path.testcases, "1-full-1.in")
    with open(sample_input, "ab") as f:
        f.write(b"\nchanged\n")

    fail_proc = subprocess.run(
        [sys.executable, str(tmt_py), "verify", "hash"],
        cwd=generated_problem.path.problem_dir,
        capture_output=True,
        text=True,
    )
    assert fail_proc.returncode == 1


def test_verify_all_reports_hash_mismatch(tmp_path: pathlib.Path):
    formatter = TerminalFormatter()
    context = _copy_temp_problem(tmp_path, "problems/verify")
    command_clean(formatter=formatter, context=context, skip_confirm=True)
    command_gen(
        formatter=formatter, context=context, verify_hash=False, show_reason=False
    )

    sample_input = os.path.join(context.path.testcases, "1-1-1.in")
    with open(sample_input, "ab") as f:
        f.write(b"\nstale\n")

    issues = command_verify(print_issues=False, formatter=formatter, context=context)

    hash_issues = [issue for issue in issues if issue.verifier_name == "hash"]
    assert len(hash_issues) == 1
    assert hash_issues[0].code == "hash_mismatch"
    assert hash_issues[0].type == TMTVerifyIssueType.ERROR
    assert hash_issues[0].related_file == sample_input
