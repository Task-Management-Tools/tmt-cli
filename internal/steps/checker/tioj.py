import copy
import json
import math
import os
import resource
import shutil
import typing
from pathlib import Path

from internal.compilation import (
    get_run_single_command,
    languages,
    make_clean,
    make_compile_target,
    recognize_language,
)
from internal.outcomes import (
    CompilationOutcome,
    CompilationResult,
    EvaluationOutcome,
    EvaluationResult,
    EvaluationStats,
)
from internal.process import Process, wait_procs
from internal.steps.utils import requires_sandbox

from .base import CheckerStep

_MAX_MESSAGE_LEN = 32768
_MAX_SCORE = 1_000_000.0
_LINE_WHITES = b" \n\r\t"
_FLOAT_MARKERS = b".eExXnN"

_TIOJ_ABR_TO_OUTCOME: dict[str, EvaluationOutcome] = {
    "AC": EvaluationOutcome.ACCEPTED,
    "WA": EvaluationOutcome.WRONG,
    "TLE": EvaluationOutcome.TIMEOUT,
    "MLE": EvaluationOutcome.RUNERROR_MEMORY,
    "OLE": EvaluationOutcome.OUTPUT_LIMIT,
    "RE": EvaluationOutcome.RUNERROR_EXITCODE,
    "SIG": EvaluationOutcome.RUNERROR_SIGNAL,
    "JRE": EvaluationOutcome.CHECKER_FAILED,
    "JE": EvaluationOutcome.CHECKER_FAILED,
    "EE": EvaluationOutcome.CHECKER_FAILED,
}


def _truncate_diff(ans: bytes, usr: bytes) -> str:
    pos = 0
    limit = min(len(ans), len(usr))
    while pos < limit and ans[pos] == usr[pos]:
        pos += 1

    def _slice(data: bytes) -> str:
        if pos <= 40 or len(data) <= 80:
            return data.decode(errors="ignore")
        part = data[pos - 40 : pos + 40].decode(errors="ignore")
        suffix = "..." if len(data) > pos + 40 else ""
        return f"...{part}{suffix}"

    return f"Expected: {_slice(ans)} | Got: {_slice(usr)}"


def _line_compare(
    ans_io: typing.BinaryIO, usr_io: typing.BinaryIO
) -> tuple[float, EvaluationOutcome, str]:
    line = 1
    while True:
        a_raw = ans_io.readline()
        u_raw = usr_io.readline()
        if a_raw == b"" and u_raw == b"":
            return 1.0, EvaluationOutcome.ACCEPTED, ""
        if a_raw == b"":
            user_lines = line - 1
            while u_raw != b"":
                if u_raw.rstrip(_LINE_WHITES) != b"":
                    return 0.0, EvaluationOutcome.WRONG, f"Unexpected line {line}"
                line += 1
                u_raw = usr_io.readline()
            return 1.0, EvaluationOutcome.ACCEPTED, ""
        if u_raw == b"":
            user_lines = line - 1
            while a_raw != b"":
                if a_raw.rstrip(_LINE_WHITES) != b"":
                    return (
                        0.0,
                        EvaluationOutcome.WRONG,
                        f"Unexpected EOF after line {user_lines}",
                    )
                line += 1
                a_raw = ans_io.readline()
            return 1.0, EvaluationOutcome.ACCEPTED, ""

        a_line = a_raw.rstrip(_LINE_WHITES)
        u_line = u_raw.rstrip(_LINE_WHITES)
        if a_line != u_line:
            return (
                0.0,
                EvaluationOutcome.WRONG,
                f"Line {line} differ. {_truncate_diff(a_line, u_line)}",
            )
        line += 1


def _strict_compare(
    ans_io: typing.BinaryIO, usr_io: typing.BinaryIO
) -> tuple[float, EvaluationOutcome, str]:
    chunk_size = 65536
    pos = 0
    while True:
        buf1 = ans_io.read(chunk_size)
        buf2 = usr_io.read(chunk_size)
        if len(buf1) != len(buf2):
            return (
                0.0,
                EvaluationOutcome.WRONG,
                f"Length differ: expected {pos + len(buf1)} bytes, got {pos + len(buf2)} bytes",
            )
        if not buf1:
            return 1.0, EvaluationOutcome.ACCEPTED, ""
        if buf1 != buf2:
            for offset, (b1, b2) in enumerate(zip(buf1, buf2)):
                if b1 != b2:
                    return (
                        0.0,
                        EvaluationOutcome.WRONG,
                        f"Byte {pos + offset} differ: expected 0x{b1:02x}, got 0x{b2:02x}",
                    )
        pos += len(buf2)


def _word_compare(
    ans_io: typing.BinaryIO,
    usr_io: typing.BinaryIO,
    cmp_fn: typing.Callable[[bytes, bytes], bool],
) -> tuple[float, EvaluationOutcome, str]:
    line = 1
    while True:
        a_raw = ans_io.readline()
        u_raw = usr_io.readline()
        if a_raw == b"" and u_raw == b"":
            return 1.0, EvaluationOutcome.ACCEPTED, ""
        if a_raw == b"":
            while u_raw != b"":
                if u_raw.split():
                    return 0.0, EvaluationOutcome.WRONG, f"Unexpected line {line}"
                line += 1
                u_raw = usr_io.readline()
            return 1.0, EvaluationOutcome.ACCEPTED, ""
        if u_raw == b"":
            user_lines = line - 1
            while a_raw != b"":
                if a_raw.split():
                    return (
                        0.0,
                        EvaluationOutcome.WRONG,
                        f"Unexpected EOF after line {user_lines}",
                    )
                line += 1
                a_raw = ans_io.readline()
            return 1.0, EvaluationOutcome.ACCEPTED, ""

        a_words = a_raw.split()
        u_words = u_raw.split()
        for idx, (aw, uw) in enumerate(zip(a_words, u_words), start=1):
            if not cmp_fn(aw, uw):
                return (
                    0.0,
                    EvaluationOutcome.WRONG,
                    f"Line {line}, word {idx} differ. {_truncate_diff(aw, uw)}",
                )
        if len(a_words) != len(u_words):
            if len(u_words) > len(a_words):
                return (
                    0.0,
                    EvaluationOutcome.WRONG,
                    f"Unexpected word: line {line}, word {len(a_words) + 1}",
                )
            return (
                0.0,
                EvaluationOutcome.WRONG,
                f"Unexpected EOL after line {line}, word {len(u_words)}",
            )
        line += 1


def _make_float_cmp(
    subtype: str, threshold: float
) -> typing.Callable[[bytes, bytes], bool]:
    def _cmp(ans_tok: bytes, usr_tok: bytes) -> bool:
        if not any(ch in ans_tok for ch in _FLOAT_MARKERS):
            return ans_tok == usr_tok
        try:
            fans = float(ans_tok)
            fusr = float(usr_tok)
        except ValueError:
            return ans_tok == usr_tok
        if math.isnan(fans) or math.isnan(fusr):
            return False
        diff = abs(fans - fusr)
        if subtype == "absolute":
            return diff <= threshold
        if subtype == "relative":
            return diff <= threshold * abs(fans)
        return diff <= threshold * max(1.0, abs(fans))

    return _cmp


def _parse_default_scoring_args(
    arguments: list[str],
) -> tuple[str, str, float] | str:
    mode = "line"
    subtype = "absolute-relative"
    threshold = 1e-6

    i = 0
    while i < len(arguments):
        arg = arguments[i]
        i += 1
        if arg == "verbose":
            continue
        mode = arg
        if mode == "float-diff" and i < len(arguments):
            subtype = arguments[i]
            i += 1
            if i < len(arguments):
                try:
                    threshold = float(arguments[i])
                except ValueError:
                    return f"Invalid float-diff threshold: {arguments[i]}"
                i += 1

    if mode not in ("line", "strict", "white-diff", "float-diff"):
        return f"Unknown TIOJ default scoring mode: {mode}"
    if mode == "float-diff":
        if subtype not in ("absolute", "relative", "absolute-relative"):
            return f"Unknown TIOJ float-diff subtype: {subtype}"
        if math.isnan(threshold) or threshold < 0:
            return f"Invalid float-diff threshold: {threshold}"
    return mode, subtype, threshold


def tioj_default_compare(
    output_io: typing.BinaryIO,
    answer_io: typing.BinaryIO,
    arguments: list[str],
) -> tuple[float, EvaluationOutcome, str]:
    parsed = _parse_default_scoring_args(arguments)
    if isinstance(parsed, str):
        return 0.0, EvaluationOutcome.CHECKER_FAILED, parsed

    mode, subtype, threshold = parsed
    if mode == "strict":
        return _strict_compare(answer_io, output_io)
    if mode == "line":
        return _line_compare(answer_io, output_io)
    if mode == "white-diff":
        return _word_compare(answer_io, output_io, lambda a, u: a == u)
    return _word_compare(answer_io, output_io, _make_float_cmp(subtype, threshold))


class _TIOJCheckerStepBase(CheckerStep):
    """Shared base for TIOJ old-style and new-style checker steps."""

    _extra_compile_flags: list[str] = []

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.limits = self.context.config
        self.compiled_checker_path: str | None = None
        self.judge_abnormally_terminated: bool = (
            self.context.config.checker.judge_abnormally_terminated
            if self.context.config.checker is not None
            else False
        )
        self._testcase_index: dict[str, int] = {
            name: idx
            for idx, name in enumerate(self.context.recipe.get_all_test_names())
        }

    @requires_sandbox
    def compile(self) -> CompilationResult:
        if self.use_default_checker:
            return CompilationResult(CompilationOutcome.SKIPPED)

        assert self.context.config.checker is not None
        assert self.context.config.checker.filename is not None

        compile_result = make_compile_target(
            context=self.context,
            directory=self.context.path.checker,
            sources=[self.context.config.checker.filename],
            target="checker",
            executable_stack_size_mib=self.limits.trusted_step_memory_limit_mib,
            extra_compile_flags=self._extra_compile_flags or None,
        )

        if compile_result.verdict is CompilationOutcome.SUCCESS:
            if compile_result.produced_file is None:
                raise FileNotFoundError("Compilation did not produce checker")
            self.compiled_checker_path = compile_result.produced_file

        return compile_result

    def clean_up(self):
        make_clean(directory=self.context.path.checker)

    @staticmethod
    def _outcome_to_tioj_abr(verdict: EvaluationOutcome, *, is_old: bool) -> str:
        match verdict:
            case (
                EvaluationOutcome.RUN_SUCCESS
                | EvaluationOutcome.NO_FILE
                | EvaluationOutcome.NO_OUTPUT
            ):
                return "NONE" if is_old else ""
            case EvaluationOutcome.TIMEOUT | EvaluationOutcome.TIMEOUT_WALL:
                return "TLE"
            case EvaluationOutcome.RUNERROR_MEMORY:
                return "MLE"
            case EvaluationOutcome.OUTPUT_LIMIT | EvaluationOutcome.RUNERROR_OUTPUT:
                return "OLE"
            case EvaluationOutcome.RUNERROR_EXITCODE:
                return "RE"
            case EvaluationOutcome.RUNERROR_SIGNAL:
                return "SIG"
            case _:
                return "JE"

    @staticmethod
    def _normalize_score(raw_score: float) -> float:
        clamped = max(-_MAX_SCORE, min(_MAX_SCORE, raw_score))
        return clamped / 100.0

    def _get_compiler_name(self, submission_file: str | None) -> str:
        if submission_file is None:
            return ""
        lang_type = recognize_language([submission_file], self.context)
        if lang_type is languages.LanguageCpp:
            return "c++20"
        if lang_type is languages.LanguagePython3:
            return "python3"
        if lang_type is languages.LanguageJava:
            return "java"
        if lang_type is languages.LanguageKotlin:
            return "kotlin"
        return ""

    def _prepare_user_files(self, stats: EvaluationStats) -> tuple[str, str]:
        assert self.sandbox is not None
        if stats.output_file is not None and Path(stats.output_file).is_file():
            user_output_file = stats.output_file
        else:
            user_output_file = self.sandbox.checker.file("empty.out")
            Path(user_output_file).touch()

        if stats.submission_file is not None and Path(stats.submission_file).is_file():
            user_code_file = stats.submission_file
        else:
            user_code_file = self.sandbox.checker.file("empty.code")
            Path(user_code_file).touch()

        return user_output_file, user_code_file

    def _run_default_checker(
        self, stats: EvaluationStats, codename: str, answer_file: str
    ) -> EvaluationResult:
        if stats.output_file is None or not Path(stats.output_file).is_file():
            return EvaluationResult(
                codename=stats.codename,
                run_stats=stats.run_stats,
                score=0.0,
                verdict=EvaluationOutcome.WRONG,
                reason="No output file produced",
                output_file=None,
                checker_ran=True,
            )

        try:
            with (
                open(stats.output_file, "rb") as output_io,
                open(answer_file, "rb") as answer_io,
            ):
                score, verdict, feedback = tioj_default_compare(
                    output_io, answer_io, self.arguments
                )
        except Exception as e:
            score, verdict, feedback = (
                0.0,
                EvaluationOutcome.CHECKER_CRASHED,
                f"Default scoring failed with exception {e}",
            )

        with open(self.context.log_file(f"{codename}.check.err"), "w") as f:
            f.write(feedback)

        return EvaluationResult(
            codename=stats.codename,
            run_stats=stats.run_stats,
            score=score,
            verdict=verdict,
            reason=feedback,
            output_file=stats.output_file,
            checker_ran=True,
        )


class TIOJOldCheckerStep(_TIOJCheckerStepBase):
    """
    CheckerStep implementing TIOJ old-style special judge behavior (`old-tioj`).

    Invocation:
        checker <user_output> <input> <answer> <compiler> <user_code> <stage> < meta_old
    """

    @staticmethod
    def _parse_old_output(
        output_text: str, run_stats
    ) -> tuple[float, EvaluationOutcome]:
        tokens = output_text.split()
        if not tokens:
            return 0.0, EvaluationOutcome.WRONG

        try:
            first = int(tokens[0])
        except ValueError:
            return 0.0, EvaluationOutcome.WRONG

        if first != 0:
            return 0.0, EvaluationOutcome.WRONG

        verdict = EvaluationOutcome.ACCEPTED
        score = 1.0
        score_overriden = False

        idx = 1
        while idx < len(tokens):
            cmd = tokens[idx]
            idx += 1
            if cmd == "SPECJUDGE_OVERRIDE_SCORE" and idx < len(tokens):
                try:
                    raw = float(tokens[idx])
                except ValueError:
                    break
                idx += 1
                if math.isfinite(raw):
                    score = _TIOJCheckerStepBase._normalize_score(raw)
                    score_overriden = True
            elif cmd == "SPECJUDGE_OVERRIDE_VERDICT" and idx < len(tokens):
                abr = tokens[idx]
                idx += 1
                mapped = _TIOJ_ABR_TO_OUTCOME.get(abr)
                if mapped is not None:
                    verdict = mapped
                    if not score_overriden and verdict is EvaluationOutcome.ACCEPTED:
                        score = 1.0
            elif cmd == "SPECJUDGE_OVERRIDE_TIME_US" and idx < len(tokens):
                try:
                    time_us = int(tokens[idx])
                except ValueError:
                    break
                idx += 1
                run_stats.cpu_time_sec = time_us / 1_000_000.0
            elif cmd == "SPECJUDGE_OVERRIDE_VSS_KIB" and idx < len(tokens):
                try:
                    int(tokens[idx])
                except ValueError:
                    break
                idx += 1
            elif cmd == "SPECJUDGE_OVERRIDE_RSS_KIB" and idx < len(tokens):
                try:
                    rss_kib = int(tokens[idx])
                except ValueError:
                    break
                idx += 1
                run_stats.max_memory_kib = rss_kib
            else:
                break

        return score, verdict

    @requires_sandbox
    def run_checker(
        self,
        stats: EvaluationStats,
        codename: str,
    ) -> EvaluationResult:
        assert self.sandbox is not None

        if (
            stats.verdict is not EvaluationOutcome.RUN_SUCCESS
            and not self.judge_abnormally_terminated
        ):
            return EvaluationResult(
                codename=stats.codename,
                run_stats=stats.run_stats,
                score=0.0,
                verdict=stats.verdict,
                reason=stats.reason,
                output_file=stats.output_file,
                checker_ran=False,
            )

        input_file = os.path.join(
            self.context.path.testcases, self.context.construct_input_filename(codename)
        )
        answer_file = os.path.join(
            self.context.path.testcases,
            self.context.construct_output_filename(codename),
        )

        self.sandbox.checker.clean()

        if self.use_default_checker:
            return self._run_default_checker(stats, codename, answer_file)

        user_output_file, user_code_file = self._prepare_user_files(stats)
        compiler_name = self._get_compiler_name(stats.submission_file)
        td_index = self._testcase_index.get(codename, 0)

        meta_file = self.sandbox.checker.file(f"{codename}.meta.in")
        orig_verdict = self._outcome_to_tioj_abr(stats.verdict, is_old=True)
        time_us = int(round(stats.run_stats.cpu_time_sec * 1_000_000))
        rss_kib = max(0, stats.run_stats.max_memory_kib)
        with open(meta_file, "w") as f:
            f.write(f"{orig_verdict}\n{td_index}\n{time_us}\n0\n{rss_kib}\n")

        assert self.compiled_checker_path is not None
        checker_exec_command = get_run_single_command(
            context=self.context,
            directory=os.path.dirname(self.compiled_checker_path),
            executable_filename_base="checker",
            executable_stack_size_mib=self.limits.trusted_step_memory_limit_mib,
        )
        assert checker_exec_command is not None

        checker_out_file = self.sandbox.checker.file(f"{codename}.check.out")
        checker_err_file = self.sandbox.checker.file(f"{codename}.check.err")

        checker_process = Process(
            checker_exec_command
            + [
                user_output_file,
                input_file,
                answer_file,
                compiler_name,
                user_code_file,
                "0",
            ],
            preexec_fn=lambda: os.chdir(self.sandbox.checker.path),
            stdin_redirect=meta_file,
            stdout_redirect=checker_out_file,
            stderr_redirect=checker_err_file,
            time_limit_sec=self.limits.trusted_step_time_limit_sec,
            memory_limit_mib=self.limits.trusted_step_memory_limit_mib,
            output_limit_mib=self.limits.trusted_step_output_limit_mib,
        )
        wait_procs([checker_process])

        shutil.copy(
            checker_out_file, self.context.log_file(os.path.basename(checker_out_file))
        )
        shutil.copy(
            checker_err_file, self.context.log_file(os.path.basename(checker_err_file))
        )

        run_stats = copy.copy(stats.run_stats)
        reason = ""
        if os.path.isfile(checker_err_file):
            with open(checker_err_file, "r", errors="replace") as f:
                reason = f.read().strip()

        if checker_process.is_timedout:
            score, verdict = 0.0, EvaluationOutcome.CHECKER_TIMEDOUT
        elif checker_process.is_signaled_exit or checker_process.exit_code != 0:
            score, verdict = 0.0, EvaluationOutcome.CHECKER_CRASHED
        else:
            with open(checker_out_file, "r", errors="replace") as f:
                score, verdict = self._parse_old_output(f.read(), run_stats)

        return EvaluationResult(
            codename=stats.codename,
            run_stats=run_stats,
            score=score,
            verdict=verdict,
            reason=reason or stats.reason,
            output_file=stats.output_file,
            checker_ran=True,
        )


class TIOJNewCheckerStep(_TIOJCheckerStepBase):
    """
    CheckerStep implementing TIOJ new-style special judge behavior (`new-tioj`).

    Invocation:
        checker <meta_json_file>
    """

    _extra_compile_flags = ["-DTIOJ_NEW_SPECJUDGE"]

    @staticmethod
    def _parse_new_output(
        output_text: str, run_stats
    ) -> tuple[float, EvaluationOutcome, str]:
        try:
            data = json.loads(output_text)
        except json.JSONDecodeError as e:
            return (
                0.0,
                EvaluationOutcome.CHECKER_FAILED,
                f"TIOJ new-style checker did not output valid JSON: {e}",
            )

        if not isinstance(data, dict):
            return (
                0.0,
                EvaluationOutcome.CHECKER_FAILED,
                "TIOJ new-style checker output must be a JSON object",
            )

        verdict = EvaluationOutcome.WRONG
        score = 0.0

        verdict_val = data.get("verdict")
        if isinstance(verdict_val, str):
            mapped = _TIOJ_ABR_TO_OUTCOME.get(verdict_val)
            if mapped is None:
                return (
                    0.0,
                    EvaluationOutcome.CHECKER_FAILED,
                    f"Unknown TIOJ verdict: {verdict_val!r}",
                )
            verdict = mapped
            if verdict is EvaluationOutcome.ACCEPTED:
                score = 1.0

        score_val = data.get("score")
        if isinstance(score_val, (int, float)) and not isinstance(score_val, bool):
            if math.isfinite(score_val):
                score = _TIOJCheckerStepBase._normalize_score(float(score_val))
        elif isinstance(score_val, str):
            try:
                parsed_score = float(score_val)
                if math.isfinite(parsed_score):
                    score = _TIOJCheckerStepBase._normalize_score(parsed_score)
            except ValueError:
                pass

        time_us = data.get("time_us")
        if isinstance(time_us, (int, float)) and not isinstance(time_us, bool):
            run_stats.cpu_time_sec = int(time_us) / 1_000_000.0

        rss_kib = data.get("rss_kib")
        if isinstance(rss_kib, (int, float)) and not isinstance(rss_kib, bool):
            run_stats.max_memory_kib = int(rss_kib)

        reason = ""
        msg_type = data.get("message_type")
        msg = data.get("message")
        if msg_type in ("text", "html") and isinstance(msg, str):
            reason = msg[:_MAX_MESSAGE_LEN]

        return score, verdict, reason

    @requires_sandbox
    def run_checker(
        self,
        stats: EvaluationStats,
        codename: str,
    ) -> EvaluationResult:
        assert self.sandbox is not None

        if (
            stats.verdict is not EvaluationOutcome.RUN_SUCCESS
            and not self.judge_abnormally_terminated
        ):
            return EvaluationResult(
                codename=stats.codename,
                run_stats=stats.run_stats,
                score=0.0,
                verdict=stats.verdict,
                reason=stats.reason,
                output_file=stats.output_file,
                checker_ran=False,
            )

        input_file = os.path.join(
            self.context.path.testcases, self.context.construct_input_filename(codename)
        )
        answer_file = os.path.join(
            self.context.path.testcases,
            self.context.construct_output_filename(codename),
        )

        self.sandbox.checker.clean()

        if self.use_default_checker:
            return self._run_default_checker(stats, codename, answer_file)

        user_output_file, user_code_file = self._prepare_user_files(stats)
        compiler_name = self._get_compiler_name(stats.submission_file)
        td_index = self._testcase_index.get(codename, 0)

        tempdir = self.sandbox.checker.subdir("tmp")
        tempdir.create()

        sol_cfg = self.context.config.solution
        output_limit_kib = (
            0
            if sol_cfg.output_limit_mib == resource.RLIM_INFINITY
            else sol_cfg.output_limit_mib * 1024
        )
        time_us = int(round(stats.run_stats.cpu_time_sec * 1_000_000))
        real_us = int(round(stats.run_stats.wall_clock_time_sec * 1_000_000))
        rss_kib = max(0, stats.run_stats.max_memory_kib)

        meta = {
            "input_file": input_file,
            "answer_file": answer_file,
            "user_output_file": user_output_file,
            "user_code_file": user_code_file,
            "problem_id": 0,
            "contest_id": 0,
            "submission_id": 0,
            "submitter_id": 0,
            "submitter_name": "",
            "submitter_nickname": "",
            "submission_time": 0,
            "compiler": compiler_name,
            "testdata_index": td_index,
            "current_stage": 0,
            "original_verdict": self._outcome_to_tioj_abr(stats.verdict, is_old=False),
            "current_time_us": time_us,
            "message_type": "",
            "message": "",
            "tempdir": tempdir.path,
            "limits": {
                "time_us": int(round(sol_cfg.time_limit_sec * 1_000_000)),
                "vss_kib": 0,
                "rss_kib": sol_cfg.memory_limit_mib * 1024,
                "output_kib": output_limit_kib,
            },
            "stats": {
                "exit_code": stats.run_stats.exit_code,
                "real_us": real_us,
                "user_us": time_us,
                "sys_us": 0,
                "max_rss_kib": rss_kib,
                "max_vss_kib": 0,
            },
        }

        meta_file = self.sandbox.checker.file(f"{codename}.meta.json")
        with open(meta_file, "w") as f:
            json.dump(meta, f)

        assert self.compiled_checker_path is not None
        checker_exec_command = get_run_single_command(
            context=self.context,
            directory=os.path.dirname(self.compiled_checker_path),
            executable_filename_base="checker",
            executable_stack_size_mib=self.limits.trusted_step_memory_limit_mib,
        )
        assert checker_exec_command is not None

        checker_out_file = self.sandbox.checker.file(f"{codename}.check.out")
        checker_err_file = self.sandbox.checker.file(f"{codename}.check.err")

        env = os.environ.copy()
        env["TMPDIR"] = tempdir.path

        checker_process = Process(
            checker_exec_command + [meta_file],
            preexec_fn=lambda: os.chdir(self.sandbox.checker.path),
            stdin=None,
            stdout_redirect=checker_out_file,
            stderr_redirect=checker_err_file,
            env=env,
            time_limit_sec=self.limits.trusted_step_time_limit_sec,
            memory_limit_mib=self.limits.trusted_step_memory_limit_mib,
            output_limit_mib=self.limits.trusted_step_output_limit_mib,
        )
        wait_procs([checker_process])

        shutil.copy(
            checker_out_file, self.context.log_file(os.path.basename(checker_out_file))
        )
        shutil.copy(
            checker_err_file, self.context.log_file(os.path.basename(checker_err_file))
        )

        run_stats = copy.copy(stats.run_stats)
        reason = ""

        if checker_process.is_timedout:
            score, verdict = 0.0, EvaluationOutcome.CHECKER_TIMEDOUT
        elif checker_process.is_signaled_exit or checker_process.exit_code != 0:
            score, verdict = 0.0, EvaluationOutcome.CHECKER_CRASHED
        else:
            with open(checker_out_file, "r", errors="replace") as f:
                score, verdict, reason = self._parse_new_output(f.read(), run_stats)

        return EvaluationResult(
            codename=stats.codename,
            run_stats=run_stats,
            score=score,
            verdict=verdict,
            reason=reason or stats.reason,
            output_file=stats.output_file,
            checker_ran=True,
        )
