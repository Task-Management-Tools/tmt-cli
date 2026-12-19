import io
import pathlib
import textwrap

import yaml

from internal.commands.gen import command_gen
from internal.commands.invoke import command_invoke
from internal.commands.verify import command_verify
from internal.context import TMTContext
from internal.context.config.config import parse_problem_yaml
from internal.context.config.parser import TMTConfigErrorsList
from internal.formatting.empty import EmptyFormatter
from internal.formatting.plain import PlainFormatter
from internal.outcomes import (
    EvaluationOutcome,
    EvaluationResult,
    ExecutionOutcome,
    TestsetResult as _TestsetResult,
    eval_outcome_to_grade_outcome,
)
from internal.process import ProcessStats
from internal.steps.checker.tioj import _tioj_default_compare
from internal.verify.verifier import TMTVerifyIssueType

SCRIPT_DIR = str(pathlib.Path(__file__).resolve().parent.parent)


def _create_tioj_problem(
    root: pathlib.Path,
    *,
    checker_cfg: dict | str | None = None,
    checker_files: dict[str, str] | None = None,
    solution_files: dict[str, str] | None = None,
    verdicts_yaml: str | None = None,
) -> pathlib.Path:
    (root / "generator").mkdir(parents=True)
    (root / "validator").mkdir(parents=True)
    (root / "solutions").mkdir(parents=True)

    problem_cfg: dict = {
        "title": "TIOJ Test Problem",
        "short_name": "tioj_test",
        "tmt_version": "latest",
        "input_extension": ".in",
        "output_extension": ".out",
        "judge_convention": "tioj",
        "problem_type": "batch",
        "validator": {"type": "default"},
        "solution": {
            "time_limit": "2 s",
            "memory_limit": "256 MiB",
            "output_limit": "64 MiB",
            "type": "default",
        },
        "answer_generation": "model.py",
    }
    if checker_cfg is not None:
        problem_cfg["checker"] = checker_cfg

    (root / "problem.yaml").write_text(yaml.safe_dump(problem_cfg))
    (root / "compiler.yaml").write_text(
        'cpp:\n  flags: ["-std=gnu++20", "-O2", "-Wall", "-Wextra"]\n'
    )

    (root / "recipe").write_text(
        textwrap.dedent("""\
            @subtask full 100
            @validation val
            gen 10
            gen 20
        """)
    )

    (root / "generator" / "gen.py").write_text("import sys\nprint(sys.argv[1])\n")
    (root / "validator" / "val.py").write_text(
        "import sys\nint(sys.stdin.read().strip())\n"
    )

    default_solutions = {
        "model.py": "print(int(input()) * 2)\n",
        "wrong.py": "print(int(input()) * 2 + 1)\n",
    }
    if solution_files:
        default_solutions.update(solution_files)
    for name, content in default_solutions.items():
        (root / "solutions" / name).write_text(content)

    if checker_files:
        (root / "checker").mkdir(parents=True)
        for name, content in checker_files.items():
            (root / "checker" / name).write_text(content)

    if verdicts_yaml is not None:
        (root / "verdicts.yaml").write_text(verdicts_yaml)

    return root


def _gen(prob_dir: pathlib.Path):
    return command_gen(
        formatter=EmptyFormatter(),
        context=TMTContext(str(prob_dir), SCRIPT_DIR),
        verify_hash=False,
        show_reason=False,
    )


def _invoke(prob_dir: pathlib.Path, solution_name: str):
    return command_invoke(
        formatter=EmptyFormatter(),
        context=TMTContext(str(prob_dir), SCRIPT_DIR),
        show_reason=False,
        submission_files=[str(prob_dir / "solutions" / solution_name)],
    )


# --- Default scoring unit tests ---


def test_tioj_default_line_compare():
    score, verdict, _ = _tioj_default_compare(
        io.BytesIO(b"hello world  \n42\t\n\n  \n"),
        io.BytesIO(b"hello world\n42\n"),
        [],
    )
    assert verdict is EvaluationOutcome.ACCEPTED
    assert score == 1.0

    # Leading whitespace is significant in line mode
    score, verdict, reason = _tioj_default_compare(
        io.BytesIO(b" hello world\n"),
        io.BytesIO(b"hello world\n"),
        ["line", "verbose"],
    )
    assert verdict is EvaluationOutcome.WRONG
    assert score == 0.0
    assert "Line 1 differ" in reason

    # Very long differing line is truncated even when mismatch is near the start
    long_a = b"X" + b"a" * 500 + b"\n"
    long_b = b"Y" + b"a" * 500 + b"\n"
    _, verdict, reason = _tioj_default_compare(
        io.BytesIO(long_a), io.BytesIO(long_b), ["line"]
    )
    assert verdict is EvaluationOutcome.WRONG
    assert len(reason) < 250


def test_tioj_default_strict_compare():
    score, verdict, _ = _tioj_default_compare(
        io.BytesIO(b"1 2\n3 4\n"),
        io.BytesIO(b"1 2\n3 4\n"),
        ["strict"],
    )
    assert verdict is EvaluationOutcome.ACCEPTED
    assert score == 1.0

    score, verdict, reason = _tioj_default_compare(
        io.BytesIO(b"1 2 \n3 4\n"),
        io.BytesIO(b"1 2\n3 4\n"),
        ["strict"],
    )
    assert verdict is EvaluationOutcome.WRONG
    assert score == 0.0
    assert "Length differ" in reason

    score, verdict, reason = _tioj_default_compare(
        io.BytesIO(b"1 2\n3 5\n"),
        io.BytesIO(b"1 2\n3 4\n"),
        ["strict"],
    )
    assert verdict is EvaluationOutcome.WRONG
    assert score == 0.0
    assert "Byte 6 differ" in reason


def test_tioj_default_white_diff():
    score, verdict, _ = _tioj_default_compare(
        io.BytesIO(b"  1   2\t3 \n\n"),
        io.BytesIO(b"1 2 3\n"),
        ["white-diff"],
    )
    assert verdict is EvaluationOutcome.ACCEPTED
    assert score == 1.0

    score, verdict, _ = _tioj_default_compare(
        io.BytesIO(b"1 2 3 4\n"),
        io.BytesIO(b"1 2 3\n"),
        ["white-diff"],
    )
    assert verdict is EvaluationOutcome.WRONG
    assert score == 0.0


def test_tioj_default_float_diff():
    # Absolute tolerance with 'verbose' interleaved
    score, verdict, _ = _tioj_default_compare(
        io.BytesIO(b"100 3.141593\n"),
        io.BytesIO(b"100 3.1415926\n"),
        ["float-diff", "verbose", "absolute", "1e-5"],
    )
    assert verdict is EvaluationOutcome.ACCEPTED
    assert score == 1.0

    # Integer tokens in answer are compared literally, not as floats
    score, verdict, _ = _tioj_default_compare(
        io.BytesIO(b"100.0 3.1415926\n"),
        io.BytesIO(b"100 3.1415926\n"),
        ["float-diff", "absolute", "1e-5"],
    )
    assert verdict is EvaluationOutcome.WRONG
    assert score == 0.0

    # Relative tolerance
    score, verdict, _ = _tioj_default_compare(
        io.BytesIO(b"1000.05\n"),
        io.BytesIO(b"1000.0\n"),
        ["float-diff", "relative", "1e-4"],
    )
    assert verdict is EvaluationOutcome.ACCEPTED
    assert score == 1.0

    # Equal infinities match, but inf does not match finite numbers or -inf
    score, verdict, _ = _tioj_default_compare(
        io.BytesIO(b"inf\n"),
        io.BytesIO(b"inf\n"),
        ["float-diff", "absolute-relative", "1e-6"],
    )
    assert verdict is EvaluationOutcome.ACCEPTED
    assert score == 1.0

    for usr_bytes in (b"1.0\n", b"-inf\n"):
        score, verdict, _ = _tioj_default_compare(
            io.BytesIO(usr_bytes),
            io.BytesIO(b"inf\n"),
            ["float-diff", "relative", "1e-6"],
        )
        assert verdict is EvaluationOutcome.WRONG
        assert score == 0.0

    # Absolute-relative failure
    score, verdict, _ = _tioj_default_compare(
        io.BytesIO(b"1.01\n"),
        io.BytesIO(b"1.0\n"),
        ["float-diff", "absolute-relative", "1e-4"],
    )
    assert verdict is EvaluationOutcome.WRONG
    assert score == 0.0


def test_tioj_default_invalid_args():
    score, verdict, reason = _tioj_default_compare(
        io.BytesIO(b"1\n"),
        io.BytesIO(b"1\n"),
        ["unknown-mode"],
    )
    assert verdict is EvaluationOutcome.CHECKER_FAILED
    assert score == 0.0
    assert "Unknown TIOJ default scoring mode" in reason

    score, verdict, reason = _tioj_default_compare(
        io.BytesIO(b"1.0\n"),
        io.BytesIO(b"1.0\n"),
        ["float-diff", "absolute", "inf"],
    )
    assert verdict is EvaluationOutcome.CHECKER_FAILED
    assert score == 0.0
    assert "Invalid float-diff threshold" in reason


# --- End-to-end TIOJ default & old specjudge tests ---


def test_tioj_default_checker(tmp_path):
    prob_dir = _create_tioj_problem(
        tmp_path / "prob",
        checker_cfg={"type": "default", "arguments": "white-diff"},
    )
    assert _gen(prob_dir)

    ac_res = _invoke(prob_dir, "model.py")
    assert ac_res
    assert ac_res.testcase_results["1-full-1"].verdict is EvaluationOutcome.ACCEPTED
    assert ac_res.testcase_results["1-full-1"].score == 1.0

    wa_res = _invoke(prob_dir, "wrong.py")
    assert wa_res
    assert wa_res.testcase_results["1-full-1"].verdict is EvaluationOutcome.WRONG
    assert wa_res.testcase_results["1-full-1"].score == 0.0


def test_tioj_old_specjudge(tmp_path):
    checker_py = textwrap.dedent("""\
        import sys

        user_out, inp, ans, compiler, user_code, stage = sys.argv[1:7]
        meta = sys.stdin.read().strip().splitlines()
        assert len(meta) == 5, f"unexpected meta: {meta}"
        assert meta[0] == "NONE", f"unexpected orig verdict: {meta[0]}"
        assert stage == "0", f"unexpected stage: {stage}"
        assert compiler == "python3", f"unexpected compiler: {compiler}"

        u = open(user_out).read().strip()
        a = open(ans).read().strip()
        if u == a:
            print("0")
        elif u == "PARTIAL":
            print("0")
            print("SPECJUDGE_OVERRIDE_SCORE 50")
            print("half points", file=sys.stderr)
        elif u == "FORCE_TLE":
            print("0")
            print("SPECJUDGE_OVERRIDE_VERDICT TLE")
        elif u == "CRASH":
            sys.exit(1)
        else:
            print("1")
            print("wrong output", file=sys.stderr)
    """)

    prob_dir = _create_tioj_problem(
        tmp_path / "prob",
        checker_cfg={
            "type": "custom",
            "filename": "checker.py",
            "specjudge_type": "old",
        },
        checker_files={"checker.py": checker_py},
        solution_files={
            "partial.py": 'print("PARTIAL")\n',
            "force_tle.py": 'print("FORCE_TLE")\n',
            "crash_chk.py": 'print("CRASH")\n',
        },
    )

    assert _gen(prob_dir)

    ac_res = _invoke(prob_dir, "model.py")
    assert ac_res.testcase_results["1-full-1"].verdict is EvaluationOutcome.ACCEPTED
    assert ac_res.testcase_results["1-full-1"].score == 1.0

    partial_res = _invoke(prob_dir, "partial.py")
    assert (
        partial_res.testcase_results["1-full-1"].verdict is EvaluationOutcome.ACCEPTED
    )
    assert partial_res.testcase_results["1-full-1"].score == 0.5
    assert partial_res.testcase_results["1-full-1"].reason == "half points"

    tle_res = _invoke(prob_dir, "force_tle.py")
    assert tle_res.testcase_results["1-full-1"].verdict is EvaluationOutcome.TIMEOUT
    assert tle_res.testcase_results["1-full-1"].score == 0.0

    crash_res = _invoke(prob_dir, "crash_chk.py")
    assert not crash_res
    assert (
        crash_res.testcase_results["1-full-1"].verdict
        is EvaluationOutcome.CHECKER_CRASHED
    )


def test_tioj_old_specjudge_judge_abnormally_terminated(tmp_path):
    checker_py = textwrap.dedent("""\
        import sys

        meta = sys.stdin.read().strip().splitlines()
        if meta[0] == "RE":
            print("0")
            print("SPECJUDGE_OVERRIDE_VERDICT WA")
            print("SPECJUDGE_OVERRIDE_SCORE 15")
            print("old specjudge caught RE", file=sys.stderr)
        else:
            print("0")
    """)

    prob_dir = _create_tioj_problem(
        tmp_path / "prob",
        checker_cfg={
            "type": "custom",
            "filename": "checker.py",
            "specjudge_type": "old",
            "judge_abnormally_terminated": True,
        },
        checker_files={"checker.py": checker_py},
        solution_files={"re.py": "import sys\nsys.exit(1)\n"},
    )

    assert _gen(prob_dir)

    res = _invoke(prob_dir, "re.py")
    tc = res.testcase_results["1-full-1"]
    assert tc.checker_ran is True
    assert tc.verdict is EvaluationOutcome.WRONG
    assert tc.score == 0.15
    assert tc.reason == "old specjudge caught RE"


# --- End-to-end TIOJ new specjudge (default) tests ---


def test_tioj_new_specjudge_cpp_macro(tmp_path):
    checker_cpp = textwrap.dedent("""\
        #ifndef TIOJ_NEW_SPECJUDGE
        #error "TIOJ_NEW_SPECJUDGE macro must be defined"
        #endif
        #include <iostream>

        int main() {
            std::cout << "{\\"verdict\\": \\"AC\\"}\\n";
            return 0;
        }
    """)

    prob_dir = _create_tioj_problem(
        tmp_path / "prob",
        checker_cfg="checker.cpp",
        checker_files={"checker.cpp": checker_cpp},
    )

    assert _gen(prob_dir)
    res = _invoke(prob_dir, "model.py")
    assert res.testcase_results["1-full-1"].verdict is EvaluationOutcome.ACCEPTED
    assert res.testcase_results["1-full-1"].score == 1.0


def test_tioj_new_specjudge_and_verify(tmp_path):
    checker_py = textwrap.dedent("""\
        import json, sys

        meta = json.load(open(sys.argv[1]))
        assert meta["compiler"] == "python3"
        assert meta["current_stage"] == 0
        u = open(meta["user_output_file"]).read().strip()
        a = open(meta["answer_file"]).read().strip()

        if u == a:
            print(json.dumps({"verdict": "AC", "message_type": "text", "message": "ok"}))
        elif u == "BAD_JSON":
            print("not json")
        elif u == "UNKNOWN_VERDICT":
            print(json.dumps({"verdict": "BOGUS"}))
        elif u == "NON_STR_VERDICT":
            print(json.dumps({"verdict": 0}))
        else:
            print(json.dumps({
                "verdict": "WA",
                "score": 25,
                "message_type": "text",
                "message": "partial wa",
            }))
    """)

    verdicts_yaml = textwrap.dedent("""\
        - filename: model.py
          verdict: AC
        - filename: wrong.py
          verdict: WA
    """)

    prob_dir = _create_tioj_problem(
        tmp_path / "prob",
        checker_cfg="checker.py",
        checker_files={"checker.py": checker_py},
        solution_files={
            "bad_json.py": 'print("BAD_JSON")\n',
            "unknown_verdict.py": 'print("UNKNOWN_VERDICT")\n',
            "non_str_verdict.py": 'print("NON_STR_VERDICT")\n',
        },
        verdicts_yaml=verdicts_yaml,
    )

    assert _gen(prob_dir)

    ac_res = _invoke(prob_dir, "model.py")
    assert ac_res.testcase_results["1-full-1"].verdict is EvaluationOutcome.ACCEPTED
    assert ac_res.testcase_results["1-full-1"].score == 1.0
    assert ac_res.testcase_results["1-full-1"].reason == "ok"

    wa_res = _invoke(prob_dir, "wrong.py")
    assert wa_res.testcase_results["1-full-1"].verdict is EvaluationOutcome.WRONG
    assert wa_res.testcase_results["1-full-1"].score == 0.25
    assert wa_res.testcase_results["1-full-1"].reason == "partial wa"

    for bad_sol in ("bad_json.py", "unknown_verdict.py", "non_str_verdict.py"):
        bad_res = _invoke(prob_dir, bad_sol)
        assert not bad_res
        assert (
            bad_res.testcase_results["1-full-1"].verdict
            is EvaluationOutcome.CHECKER_FAILED
        )

    issues = command_verify(
        print_issues=False,
        formatter=EmptyFormatter(),
        context=TMTContext(str(prob_dir), SCRIPT_DIR),
    )
    assert not any(issue.type == TMTVerifyIssueType.ERROR for issue in issues)


def test_tioj_new_specjudge_judge_abnormally_terminated(tmp_path):
    checker_py = textwrap.dedent("""\
        import json, sys

        meta = json.load(open(sys.argv[1]))
        orig = meta["original_verdict"]
        if orig == "RE":
            print(json.dumps({
                "verdict": "WA",
                "score": 10,
                "message_type": "text",
                "message": "converted RE to WA",
            }))
        else:
            print(json.dumps({"verdict": "AC"}))
    """)

    prob_dir = _create_tioj_problem(
        tmp_path / "prob",
        checker_cfg={
            "type": "custom",
            "filename": "checker.py",
            "judge_abnormally_terminated": True,
        },
        checker_files={"checker.py": checker_py},
        solution_files={"re.py": "import sys\nsys.exit(1)\n"},
    )

    assert _gen(prob_dir)

    res = _invoke(prob_dir, "re.py")
    tc = res.testcase_results["1-full-1"]
    assert tc.checker_ran is True
    assert tc.verdict is EvaluationOutcome.WRONG
    assert tc.score == 0.1
    assert tc.reason == "converted RE to WA"


def test_tioj_skips_checker_on_abnormal_exit_by_default(tmp_path):
    checker_py = textwrap.dedent("""\
        import json
        print(json.dumps({"verdict": "AC"}))
    """)

    prob_dir = _create_tioj_problem(
        tmp_path / "prob",
        checker_cfg="checker.py",
        checker_files={"checker.py": checker_py},
        solution_files={"re.py": "import sys\nsys.exit(1)\n"},
    )

    assert _gen(prob_dir)

    res = _invoke(prob_dir, "re.py")
    tc = res.testcase_results["1-full-1"]
    assert tc.checker_ran is False
    assert tc.verdict is EvaluationOutcome.RUNERROR_EXITCODE
    assert tc.score == 0.0


# --- Config, outcomes, and formatter tests ---


def _base_config(judge_convention: str, checker: dict) -> dict:
    return {
        "title": "Test",
        "short_name": "test",
        "tmt_version": "latest",
        "input_extension": ".in",
        "output_extension": ".out",
        "judge_convention": judge_convention,
        "problem_type": "batch",
        "validator": {"type": "default"},
        "solution": {
            "time_limit": "1 s",
            "memory_limit": "256 MiB",
            "output_limit": "64 MiB",
            "type": "default",
        },
        "answer_generation": "model.cpp",
        "checker": checker,
    }


def test_tioj_checker_config_validation():
    for convention in ("icpc", "cms"):
        parsed = parse_problem_yaml(
            _base_config(
                convention,
                {
                    "type": "custom",
                    "filename": "checker.cpp",
                    "specjudge_type": "old",
                    "judge_abnormally_terminated": True,
                },
            )
        )
        assert isinstance(parsed, TMTConfigErrorsList)
        assert any("specjudge_type" in e.what for e in parsed)
        assert any("judge_abnormally_terminated" in e.what for e in parsed)

    # specjudge_type and judge_abnormally_terminated rejected for default checker
    parsed = parse_problem_yaml(
        _base_config(
            "tioj",
            {
                "type": "default",
                "specjudge_type": "old",
                "judge_abnormally_terminated": True,
            },
        )
    )
    assert isinstance(parsed, TMTConfigErrorsList)
    assert any("specjudge_type" in e.what for e in parsed)
    assert any("judge_abnormally_terminated" in e.what for e in parsed)

    # arguments rejected for custom checker under tioj
    parsed = parse_problem_yaml(
        _base_config(
            "tioj",
            {
                "type": "custom",
                "filename": "checker.cpp",
                "arguments": "strict",
            },
        )
    )
    assert isinstance(parsed, TMTConfigErrorsList)
    assert any("checker.arguments" in e.what for e in parsed)


def test_outcomes_and_formatter_for_tioj(capsys):
    stats = ProcessStats(
        processes=1,
        cpu_time_sec=0.1,
        wall_clock_time_sec=0.1,
        timer_triggered=False,
        max_memory_upper_bound_kib=0,
        max_memory_kib=1024,
        exit_code=0,
        exit_signal=0,
    )

    # TIOJ checker can return TLE/RE during gen -> grade outcome is FAILED, not ValueError
    for verdict in (
        EvaluationOutcome.TIMEOUT,
        EvaluationOutcome.RUNERROR_EXITCODE,
        EvaluationOutcome.OUTPUT_LIMIT,
    ):
        res = EvaluationResult(
            codename="1-1", run_stats=stats, score=0.0, verdict=verdict
        )
        assert eval_outcome_to_grade_outcome(res) is ExecutionOutcome.FAILED

    # TestsetResult.combine tie-breaks AC(0.0) against WA(0.0)
    ts = _TestsetResult(testset_name="sub", max_score=100)
    ts.combine(
        EvaluationResult(
            codename="1-1",
            run_stats=stats,
            score=0.0,
            verdict=EvaluationOutcome.ACCEPTED,
        )
    )
    ts.combine(
        EvaluationResult(
            codename="1-2", run_stats=stats, score=0.0, verdict=EvaluationOutcome.WRONG
        )
    )
    assert ts.verdict is EvaluationOutcome.WRONG
    assert ts.worst_testcase == "1-2"

    # PlainFormatter.print_checker_status respects checker_ran
    fmt = PlainFormatter()
    fmt.print_checker_status(
        EvaluationResult(
            codename="1-1",
            run_stats=stats,
            score=0.0,
            verdict=EvaluationOutcome.TIMEOUT,
            checker_ran=True,
        )
    )
    assert "[OK]" in capsys.readouterr().out

    fmt.print_checker_status(
        EvaluationResult(
            codename="1-1",
            run_stats=stats,
            score=0.0,
            verdict=EvaluationOutcome.WRONG,
            checker_ran=False,
        )
    )
    assert "[SKIP]" in capsys.readouterr().out
