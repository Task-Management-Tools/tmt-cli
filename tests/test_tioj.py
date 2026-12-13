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
from internal.outcomes import EvaluationOutcome
from internal.steps.checker.tioj import tioj_default_compare
from internal.verify.verifier import TMTVerifyIssueType

SCRIPT_DIR = str(pathlib.Path(__file__).resolve().parent.parent)


def _create_tioj_problem(
    root: pathlib.Path,
    *,
    judge_convention: str,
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
        "judge_convention": judge_convention,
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


# --- Default scoring unit tests ---


def test_tioj_default_line_compare():
    score, verdict, _ = tioj_default_compare(
        io.BytesIO(b"hello world  \n42\t\n\n  \n"),
        io.BytesIO(b"hello world\n42\n"),
        [],
    )
    assert verdict is EvaluationOutcome.ACCEPTED
    assert score == 1.0

    # Leading whitespace is significant in line mode
    score, verdict, reason = tioj_default_compare(
        io.BytesIO(b" hello world\n"),
        io.BytesIO(b"hello world\n"),
        ["line", "verbose"],
    )
    assert verdict is EvaluationOutcome.WRONG
    assert score == 0.0
    assert "Line 1 differ" in reason


def test_tioj_default_strict_compare():
    score, verdict, _ = tioj_default_compare(
        io.BytesIO(b"1 2\n3 4\n"),
        io.BytesIO(b"1 2\n3 4\n"),
        ["strict"],
    )
    assert verdict is EvaluationOutcome.ACCEPTED
    assert score == 1.0

    score, verdict, reason = tioj_default_compare(
        io.BytesIO(b"1 2 \n3 4\n"),
        io.BytesIO(b"1 2\n3 4\n"),
        ["strict"],
    )
    assert verdict is EvaluationOutcome.WRONG
    assert score == 0.0
    assert "Length differ" in reason or "Byte" in reason


def test_tioj_default_white_diff():
    score, verdict, _ = tioj_default_compare(
        io.BytesIO(b"  1   2\t3 \n\n"),
        io.BytesIO(b"1 2 3\n"),
        ["white-diff"],
    )
    assert verdict is EvaluationOutcome.ACCEPTED
    assert score == 1.0

    score, verdict, _ = tioj_default_compare(
        io.BytesIO(b"1 2 3 4\n"),
        io.BytesIO(b"1 2 3\n"),
        ["white-diff"],
    )
    assert verdict is EvaluationOutcome.WRONG
    assert score == 0.0


def test_tioj_default_float_diff():
    # Absolute tolerance
    score, verdict, _ = tioj_default_compare(
        io.BytesIO(b"100 3.141593\n"),
        io.BytesIO(b"100 3.1415926\n"),
        ["float-diff", "absolute", "1e-5"],
    )
    assert verdict is EvaluationOutcome.ACCEPTED
    assert score == 1.0

    # Integer tokens in answer are compared literally, not as floats
    score, verdict, _ = tioj_default_compare(
        io.BytesIO(b"100.0 3.1415926\n"),
        io.BytesIO(b"100 3.1415926\n"),
        ["float-diff", "absolute", "1e-5"],
    )
    assert verdict is EvaluationOutcome.WRONG
    assert score == 0.0

    # Relative tolerance
    score, verdict, _ = tioj_default_compare(
        io.BytesIO(b"1000.05\n"),
        io.BytesIO(b"1000.0\n"),
        ["float-diff", "relative", "1e-4"],
    )
    assert verdict is EvaluationOutcome.ACCEPTED
    assert score == 1.0

    # Absolute-relative failure
    score, verdict, _ = tioj_default_compare(
        io.BytesIO(b"1.01\n"),
        io.BytesIO(b"1.0\n"),
        ["float-diff", "absolute-relative", "1e-4"],
    )
    assert verdict is EvaluationOutcome.WRONG
    assert score == 0.0


def test_tioj_default_invalid_args():
    score, verdict, reason = tioj_default_compare(
        io.BytesIO(b"1\n"),
        io.BytesIO(b"1\n"),
        ["unknown-mode"],
    )
    assert verdict is EvaluationOutcome.CHECKER_FAILED
    assert score == 0.0
    assert "Unknown TIOJ default scoring mode" in reason


# --- End-to-end old-tioj tests ---


def test_old_tioj_default_checker(tmp_path):
    prob_dir = _create_tioj_problem(
        tmp_path / "prob",
        judge_convention="old-tioj",
        checker_cfg={"type": "default", "arguments": "white-diff"},
    )
    ctx = TMTContext(str(prob_dir), SCRIPT_DIR)
    gen_res = command_gen(
        formatter=EmptyFormatter(), context=ctx, verify_hash=False, show_reason=False
    )
    assert gen_res

    ac_res = command_invoke(
        formatter=EmptyFormatter(),
        context=TMTContext(str(prob_dir), SCRIPT_DIR),
        show_reason=False,
        submission_files=[str(prob_dir / "solutions" / "model.py")],
    )
    assert ac_res
    assert ac_res.testcase_results["1-full-1"].verdict is EvaluationOutcome.ACCEPTED
    assert ac_res.testcase_results["1-full-1"].score == 1.0

    wa_res = command_invoke(
        formatter=EmptyFormatter(),
        context=TMTContext(str(prob_dir), SCRIPT_DIR),
        show_reason=False,
        submission_files=[str(prob_dir / "solutions" / "wrong.py")],
    )
    assert wa_res
    assert wa_res.testcase_results["1-full-1"].verdict is EvaluationOutcome.WRONG
    assert wa_res.testcase_results["1-full-1"].score == 0.0


def test_old_tioj_custom_checker(tmp_path):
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
        judge_convention="old-tioj",
        checker_cfg="checker.py",
        checker_files={"checker.py": checker_py},
        solution_files={
            "partial.py": 'print("PARTIAL")\n',
            "force_tle.py": 'print("FORCE_TLE")\n',
            "crash_chk.py": 'print("CRASH")\n',
        },
    )

    gen_res = command_gen(
        formatter=EmptyFormatter(),
        context=TMTContext(str(prob_dir), SCRIPT_DIR),
        verify_hash=False,
        show_reason=False,
    )
    assert gen_res

    ac_res = command_invoke(
        formatter=EmptyFormatter(),
        context=TMTContext(str(prob_dir), SCRIPT_DIR),
        show_reason=False,
        submission_files=[str(prob_dir / "solutions" / "model.py")],
    )
    assert ac_res.testcase_results["1-full-1"].verdict is EvaluationOutcome.ACCEPTED
    assert ac_res.testcase_results["1-full-1"].score == 1.0

    partial_res = command_invoke(
        formatter=EmptyFormatter(),
        context=TMTContext(str(prob_dir), SCRIPT_DIR),
        show_reason=False,
        submission_files=[str(prob_dir / "solutions" / "partial.py")],
    )
    assert (
        partial_res.testcase_results["1-full-1"].verdict is EvaluationOutcome.ACCEPTED
    )
    assert partial_res.testcase_results["1-full-1"].score == 0.5
    assert partial_res.testcase_results["1-full-1"].reason == "half points"

    tle_res = command_invoke(
        formatter=EmptyFormatter(),
        context=TMTContext(str(prob_dir), SCRIPT_DIR),
        show_reason=False,
        submission_files=[str(prob_dir / "solutions" / "force_tle.py")],
    )
    assert tle_res.testcase_results["1-full-1"].verdict is EvaluationOutcome.TIMEOUT

    crash_res = command_invoke(
        formatter=EmptyFormatter(),
        context=TMTContext(str(prob_dir), SCRIPT_DIR),
        show_reason=False,
        submission_files=[str(prob_dir / "solutions" / "crash_chk.py")],
    )
    assert not crash_res
    assert (
        crash_res.testcase_results["1-full-1"].verdict
        is EvaluationOutcome.CHECKER_CRASHED
    )


# --- End-to-end new-tioj tests ---


def test_new_tioj_custom_cpp_checker_and_verify(tmp_path):
    checker_cpp = textwrap.dedent("""\
        #ifndef TIOJ_NEW_SPECJUDGE
        #error "TIOJ_NEW_SPECJUDGE macro must be defined"
        #endif
        #include <fstream>
        #include <iostream>
        #include <string>

        int main(int argc, char** argv) {
            if (argc < 2) return 2;
            std::ifstream meta_in(argv[1]);
            std::string meta((std::istreambuf_iterator<char>(meta_in)),
                             std::istreambuf_iterator<char>());
            // Extract user_output_file and answer_file simply from JSON
            auto extract = [&](const std::string& key) {
                std::string pat = "\\"" + key + "\\": \\"";
                auto p = meta.find(pat);
                p += pat.size();
                auto q = meta.find('"', p);
                return meta.substr(p, q - p);
            };
            std::ifstream fu(extract("user_output_file"));
            std::ifstream fa(extract("answer_file"));
            std::string u, a;
            fu >> u;
            fa >> a;
            if (u == a) {
                std::cout << "{\\"verdict\\": \\"AC\\", \\"message_type\\": \\"text\\", \\"message\\": \\"ok\\"}\\n";
            } else if (u == "BAD_JSON") {
                std::cout << "not json\\n";
            } else {
                std::cout << "{\\"verdict\\": \\"WA\\", \\"score\\": 25, \\"message_type\\": \\"text\\", \\"message\\": \\"partial wa\\"}\\n";
            }
            return 0;
        }
    """)

    verdicts_yaml = textwrap.dedent("""\
        - filename: model.py
          verdict: AC
        - filename: wrong.py
          verdict: WA
    """)

    prob_dir = _create_tioj_problem(
        tmp_path / "prob",
        judge_convention="new-tioj",
        checker_cfg="checker.cpp",
        checker_files={"checker.cpp": checker_cpp},
        solution_files={"bad_json.py": 'print("BAD_JSON")\n'},
        verdicts_yaml=verdicts_yaml,
    )

    gen_res = command_gen(
        formatter=EmptyFormatter(),
        context=TMTContext(str(prob_dir), SCRIPT_DIR),
        verify_hash=False,
        show_reason=False,
    )
    assert gen_res

    ac_res = command_invoke(
        formatter=EmptyFormatter(),
        context=TMTContext(str(prob_dir), SCRIPT_DIR),
        show_reason=False,
        submission_files=[str(prob_dir / "solutions" / "model.py")],
    )
    assert ac_res.testcase_results["1-full-1"].verdict is EvaluationOutcome.ACCEPTED
    assert ac_res.testcase_results["1-full-1"].score == 1.0
    assert ac_res.testcase_results["1-full-1"].reason == "ok"

    wa_res = command_invoke(
        formatter=EmptyFormatter(),
        context=TMTContext(str(prob_dir), SCRIPT_DIR),
        show_reason=False,
        submission_files=[str(prob_dir / "solutions" / "wrong.py")],
    )
    assert wa_res.testcase_results["1-full-1"].verdict is EvaluationOutcome.WRONG
    assert wa_res.testcase_results["1-full-1"].score == 0.25
    assert wa_res.testcase_results["1-full-1"].reason == "partial wa"

    bad_json_res = command_invoke(
        formatter=EmptyFormatter(),
        context=TMTContext(str(prob_dir), SCRIPT_DIR),
        show_reason=False,
        submission_files=[str(prob_dir / "solutions" / "bad_json.py")],
    )
    assert not bad_json_res
    assert (
        bad_json_res.testcase_results["1-full-1"].verdict
        is EvaluationOutcome.CHECKER_FAILED
    )

    issues = command_verify(
        print_issues=False,
        formatter=EmptyFormatter(),
        context=TMTContext(str(prob_dir), SCRIPT_DIR),
    )
    assert not any(issue.type == TMTVerifyIssueType.ERROR for issue in issues)


def test_new_tioj_judge_abnormally_terminated(tmp_path):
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
        judge_convention="new-tioj",
        checker_cfg={
            "type": "custom",
            "filename": "checker.py",
            "judge_abnormally_terminated": True,
        },
        checker_files={"checker.py": checker_py},
        solution_files={"re.py": "import sys\nsys.exit(1)\n"},
    )

    assert command_gen(
        formatter=EmptyFormatter(),
        context=TMTContext(str(prob_dir), SCRIPT_DIR),
        verify_hash=False,
        show_reason=False,
    )

    res = command_invoke(
        formatter=EmptyFormatter(),
        context=TMTContext(str(prob_dir), SCRIPT_DIR),
        show_reason=False,
        submission_files=[str(prob_dir / "solutions" / "re.py")],
    )
    tc = res.testcase_results["1-full-1"]
    assert tc.checker_ran is True
    assert tc.verdict is EvaluationOutcome.WRONG
    assert tc.score == 0.1
    assert tc.reason == "converted RE to WA"


def test_new_tioj_skips_checker_on_abnormal_exit_by_default(tmp_path):
    checker_py = textwrap.dedent("""\
        import json
        print(json.dumps({"verdict": "AC"}))
    """)

    prob_dir = _create_tioj_problem(
        tmp_path / "prob",
        judge_convention="new-tioj",
        checker_cfg="checker.py",
        checker_files={"checker.py": checker_py},
        solution_files={"re.py": "import sys\nsys.exit(1)\n"},
    )

    assert command_gen(
        formatter=EmptyFormatter(),
        context=TMTContext(str(prob_dir), SCRIPT_DIR),
        verify_hash=False,
        show_reason=False,
    )

    res = command_invoke(
        formatter=EmptyFormatter(),
        context=TMTContext(str(prob_dir), SCRIPT_DIR),
        show_reason=False,
        submission_files=[str(prob_dir / "solutions" / "re.py")],
    )
    tc = res.testcase_results["1-full-1"]
    assert tc.checker_ran is False
    assert tc.verdict is EvaluationOutcome.RUNERROR_EXITCODE
    assert tc.score == 0.0


def test_judge_abnormally_terminated_rejected_for_non_tioj():
    for convention in ("icpc", "cms"):
        cfg = {
            "title": "Test",
            "short_name": "test",
            "tmt_version": "latest",
            "input_extension": ".in",
            "output_extension": ".out",
            "judge_convention": convention,
            "problem_type": "batch",
            "validator": {"type": "default"},
            "solution": {
                "time_limit": "1 s",
                "memory_limit": "256 MiB",
                "output_limit": "64 MiB",
                "type": "default",
            },
            "answer_generation": "model.cpp",
            "checker": {
                "type": "custom",
                "filename": "checker.cpp",
                "judge_abnormally_terminated": True,
            },
        }
        parsed = parse_problem_yaml(cfg)
        assert isinstance(parsed, TMTConfigErrorsList)
        assert any("judge_abnormally_terminated" in e.what for e in parsed)
