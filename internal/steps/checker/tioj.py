import copy
import dataclasses
import json
import math
import os
import resource
import shutil
import subprocess
from collections.abc import Callable
from pathlib import Path
from typing import BinaryIO, TypeGuard

from internal.compilation import (
    get_run_single_command,
    languages,
    make_clean,
    make_compile_target,
    recognize_language,
)
from internal.context.config.checker import TIOJSpecjudgeType
from internal.outcomes import (
    CompilationOutcome,
    CompilationResult,
    EvaluationOutcome,
    EvaluationResult,
    EvaluationStats,
)
from internal.process import Process, ProcessStats, wait_procs
from internal.steps.utils import requires_sandbox

from .base import CheckerStep

_DIFF_CONTEXT_RADIUS = 40
_DIFF_MAX_LEN = _DIFF_CONTEXT_RADIUS * 2
_STRICT_CHUNK_SIZE = 65536
_US_PER_SEC = 1_000_000
_KIB_PER_MIB = 1024
_SCORE_SCALE = 100.0
_MAX_MESSAGE_LEN = 32768
_MAX_SCORE = 1_000_000.0
_LINE_WHITES = b" \n\r\t"
_FLOAT_MARKERS = b".eExXnN"

_TIOJ_VERDICT_TO_OUTCOME: dict[str, EvaluationOutcome] = {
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

_LANGUAGE_TO_TIOJ_COMPILER: dict[type, str] = {
    languages.LanguageCpp: "c++20",
    languages.LanguagePython3: "python3",
    languages.LanguageJava: "java",
    languages.LanguageKotlin: "kotlin",
}


@dataclasses.dataclass(frozen=True)
class _DefaultScoringConfig:
    mode: str
    subtype: str
    threshold: float


@dataclasses.dataclass(frozen=True)
class _CheckerInvocation:
    args: list[str]
    stdin_redirect: str | None = None
    env: dict[str, str] | None = None


def _sec_to_us(sec: float) -> int:
    return int(round(sec * _US_PER_SEC))


def _is_finite_number(val: object) -> TypeGuard[int | float]:
    return (
        isinstance(val, (int, float))
        and not isinstance(val, bool)
        and math.isfinite(val)
    )


def _truncate_diff(ans: bytes, usr: bytes) -> str:
    pos = 0
    limit = min(len(ans), len(usr))
    while pos < limit and ans[pos] == usr[pos]:
        pos += 1

    def _slice(data: bytes) -> str:
        if len(data) <= _DIFF_MAX_LEN:
            return data.decode(errors="ignore")
        if pos <= _DIFF_CONTEXT_RADIUS:
            return f"{data[:_DIFF_MAX_LEN].decode(errors='ignore')}..."
        part = data[pos - _DIFF_CONTEXT_RADIUS : pos + _DIFF_CONTEXT_RADIUS].decode(
            errors="ignore"
        )
        suffix = "..." if len(data) > pos + _DIFF_CONTEXT_RADIUS else ""
        return f"...{part}{suffix}"

    return f"Expected: {_slice(ans)} | Got: {_slice(usr)}"


def _check_trailing_empty(
    stream: BinaryIO,
    first_raw: bytes,
    line: int,
    is_nonempty: Callable[[bytes], bool],
    eof_message: Callable[[int], str],
) -> tuple[float, EvaluationOutcome, str]:
    raw = first_raw
    while raw != b"":
        if is_nonempty(raw):
            return 0.0, EvaluationOutcome.WRONG, eof_message(line)
        line += 1
        raw = stream.readline()
    return 1.0, EvaluationOutcome.ACCEPTED, ""


def _line_compare(
    ans_io: BinaryIO, usr_io: BinaryIO
) -> tuple[float, EvaluationOutcome, str]:
    def _is_nonempty(raw: bytes) -> bool:
        return raw.rstrip(_LINE_WHITES) != b""

    line = 1
    while True:
        a_raw = ans_io.readline()
        u_raw = usr_io.readline()
        if a_raw == b"" and u_raw == b"":
            return 1.0, EvaluationOutcome.ACCEPTED, ""
        if a_raw == b"":
            return _check_trailing_empty(
                usr_io, u_raw, line, _is_nonempty, lambda ln: f"Unexpected line {ln}"
            )
        if u_raw == b"":
            user_lines = line - 1
            return _check_trailing_empty(
                ans_io,
                a_raw,
                line,
                _is_nonempty,
                lambda _: f"Unexpected EOF after line {user_lines}",
            )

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
    ans_io: BinaryIO, usr_io: BinaryIO
) -> tuple[float, EvaluationOutcome, str]:
    pos = 0
    while True:
        buf1 = ans_io.read(_STRICT_CHUNK_SIZE)
        buf2 = usr_io.read(_STRICT_CHUNK_SIZE)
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
    ans_io: BinaryIO,
    usr_io: BinaryIO,
    cmp_fn: Callable[[bytes, bytes], bool],
) -> tuple[float, EvaluationOutcome, str]:
    def _is_nonempty(raw: bytes) -> bool:
        return bool(raw.split())

    line = 1
    while True:
        a_raw = ans_io.readline()
        u_raw = usr_io.readline()
        if a_raw == b"" and u_raw == b"":
            return 1.0, EvaluationOutcome.ACCEPTED, ""
        if a_raw == b"":
            return _check_trailing_empty(
                usr_io, u_raw, line, _is_nonempty, lambda ln: f"Unexpected line {ln}"
            )
        if u_raw == b"":
            user_lines = line - 1
            return _check_trailing_empty(
                ans_io,
                a_raw,
                line,
                _is_nonempty,
                lambda _: f"Unexpected EOF after line {user_lines}",
            )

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


def _make_float_cmp(subtype: str, threshold: float) -> Callable[[bytes, bytes], bool]:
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
        if fans == fusr:
            return True
        if math.isinf(fans) or math.isinf(fusr):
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
) -> _DefaultScoringConfig | str:
    mode = "line"
    subtype = "absolute-relative"
    threshold = 1e-6

    # 'verbose' is accepted anywhere as a no-op for TIOJ compatibility
    filtered = [arg for arg in arguments if arg != "verbose"]
    i = 0
    while i < len(filtered):
        mode = filtered[i]
        i += 1
        if mode == "float-diff" and i < len(filtered):
            subtype = filtered[i]
            i += 1
            if i < len(filtered):
                try:
                    threshold = float(filtered[i])
                except ValueError:
                    return f"Invalid float-diff threshold: {filtered[i]}"
                i += 1

    if mode not in ("line", "strict", "white-diff", "float-diff"):
        return f"Unknown TIOJ default scoring mode: {mode}"
    if mode == "float-diff":
        if subtype not in ("absolute", "relative", "absolute-relative"):
            return f"Unknown TIOJ float-diff subtype: {subtype}"
        if not math.isfinite(threshold) or threshold < 0:
            return f"Invalid float-diff threshold: {threshold}"
    return _DefaultScoringConfig(mode=mode, subtype=subtype, threshold=threshold)


def _tioj_default_compare(
    output_io: BinaryIO,
    answer_io: BinaryIO,
    arguments: list[str],
) -> tuple[float, EvaluationOutcome, str]:
    parsed = _parse_default_scoring_args(arguments)
    if isinstance(parsed, str):
        return 0.0, EvaluationOutcome.CHECKER_FAILED, parsed

    if parsed.mode == "strict":
        return _strict_compare(answer_io, output_io)
    if parsed.mode == "line":
        return _line_compare(answer_io, output_io)
    if parsed.mode == "white-diff":
        return _word_compare(answer_io, output_io, lambda a, u: a == u)
    return _word_compare(
        answer_io, output_io, _make_float_cmp(parsed.subtype, parsed.threshold)
    )


class TIOJCheckerStep(CheckerStep):
    """
    CheckerStep implementing TIOJ default scoring and custom special judges
    (new-style JSON metadata by default, or old-style argv/stdin when
    `checker.specjudge_type` is `old`).
    """

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.limits = self.context.config
        self.compiled_checker_path: str | None = None
        checker_cfg = self.context.config.checker
        self.specjudge_type: TIOJSpecjudgeType = (
            checker_cfg.specjudge_type
            if checker_cfg is not None and checker_cfg.specjudge_type is not None
            else TIOJSpecjudgeType.NEW
        )
        self.judge_abnormally_terminated: bool = (
            checker_cfg.judge_abnormally_terminated
            if checker_cfg is not None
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

        extra_flags = (
            ["-DTIOJ_NEW_SPECJUDGE"]
            if self.specjudge_type is TIOJSpecjudgeType.NEW
            else None
        )
        compile_result = make_compile_target(
            context=self.context,
            directory=self.context.path.checker,
            sources=[self.context.config.checker.filename],
            target="checker",
            executable_stack_size_mib=self.limits.trusted_step_memory_limit_mib,
            extra_compile_flags=extra_flags,
        )

        if compile_result.verdict is CompilationOutcome.SUCCESS:
            if compile_result.produced_file is None:
                raise FileNotFoundError("Compilation did not produce checker")
            self.compiled_checker_path = compile_result.produced_file

        return compile_result

    def clean_up(self) -> None:
        make_clean(directory=self.context.path.checker)

    @staticmethod
    def _outcome_to_tioj_verdict(verdict: EvaluationOutcome, *, is_old: bool) -> str:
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
        return clamped / _SCORE_SCALE

    def _get_compiler_name(self, submission_file: str | None) -> str:
        if submission_file is None:
            return ""
        lang_type = recognize_language([submission_file], self.context)
        return _LANGUAGE_TO_TIOJ_COMPILER.get(lang_type, "") if lang_type else ""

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
                score, verdict, feedback = _tioj_default_compare(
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

    def _prepare_invocation(
        self,
        stats: EvaluationStats,
        codename: str,
        input_file: str,
        answer_file: str,
        user_output_file: str,
        user_code_file: str,
        compiler_name: str,
        td_index: int,
    ) -> _CheckerInvocation:
        if self.specjudge_type is TIOJSpecjudgeType.OLD:
            return self._prepare_old_invocation(
                stats=stats,
                codename=codename,
                input_file=input_file,
                answer_file=answer_file,
                user_output_file=user_output_file,
                user_code_file=user_code_file,
                compiler_name=compiler_name,
                td_index=td_index,
            )
        return self._prepare_new_invocation(
            stats=stats,
            codename=codename,
            input_file=input_file,
            answer_file=answer_file,
            user_output_file=user_output_file,
            user_code_file=user_code_file,
            compiler_name=compiler_name,
            td_index=td_index,
        )

    def _parse_checker_output(
        self, stdout_text: str, stderr_text: str, run_stats: ProcessStats
    ) -> tuple[float, EvaluationOutcome, str]:
        if self.specjudge_type is TIOJSpecjudgeType.OLD:
            return self._parse_old_output(stdout_text, stderr_text, run_stats)
        return self._parse_new_output(stdout_text, stderr_text, run_stats)

    @requires_sandbox
    def run_checker(
        self,
        stats: EvaluationStats,
        codename: str,
    ) -> EvaluationResult:
        assert self.sandbox is not None

        if stats.verdict is not EvaluationOutcome.RUN_SUCCESS and (
            self.use_default_checker or not self.judge_abnormally_terminated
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

        invocation = self._prepare_invocation(
            stats=stats,
            codename=codename,
            input_file=input_file,
            answer_file=answer_file,
            user_output_file=user_output_file,
            user_code_file=user_code_file,
            compiler_name=compiler_name,
            td_index=td_index,
        )

        assert self.compiled_checker_path is not None
        checker_exec_command = get_run_single_command(
            context=self.context,
            directory=os.path.dirname(self.compiled_checker_path),
            executable_filename_base="checker",
            executable_stack_size_mib=self.limits.trusted_step_memory_limit_mib,
        )
        assert checker_exec_command is not None

        checker_dir = self.sandbox.checker.path
        checker_out_file = self.sandbox.checker.file(f"{codename}.check.out")
        checker_err_file = self.sandbox.checker.file(f"{codename}.check.err")

        checker_process = Process(
            checker_exec_command + invocation.args,
            preexec_fn=lambda: os.chdir(checker_dir),
            stdin=subprocess.DEVNULL if invocation.stdin_redirect is None else None,
            stdin_redirect=invocation.stdin_redirect,
            stdout_redirect=checker_out_file,
            stderr_redirect=checker_err_file,
            env=invocation.env,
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
        stderr_text = ""
        if os.path.isfile(checker_err_file):
            with open(checker_err_file, "r", errors="replace") as f:
                stderr_text = f.read().strip()

        if checker_process.is_timedout:
            score, verdict, reason = (
                0.0,
                EvaluationOutcome.CHECKER_TIMEDOUT,
                stderr_text,
            )
        elif checker_process.is_signaled_exit or checker_process.exit_code != 0:
            score, verdict, reason = 0.0, EvaluationOutcome.CHECKER_CRASHED, stderr_text
        else:
            with open(checker_out_file, "r", errors="replace") as f:
                stdout_text = f.read()
            score, verdict, reason = self._parse_checker_output(
                stdout_text, stderr_text, run_stats
            )

        return EvaluationResult(
            codename=stats.codename,
            run_stats=run_stats,
            score=score,
            verdict=verdict,
            reason=reason or stats.reason,
            output_file=stats.output_file,
            checker_ran=True,
        )

    # --- Old-style special judge (`specjudge_type: old`) ---

    def _prepare_old_invocation(
        self,
        stats: EvaluationStats,
        codename: str,
        input_file: str,
        answer_file: str,
        user_output_file: str,
        user_code_file: str,
        compiler_name: str,
        td_index: int,
    ) -> _CheckerInvocation:
        assert self.sandbox is not None
        meta_file = self.sandbox.checker.file(f"{codename}.meta.in")
        orig_verdict = self._outcome_to_tioj_verdict(stats.verdict, is_old=True)
        time_us = _sec_to_us(stats.run_stats.cpu_time_sec)
        rss_kib = max(0, stats.run_stats.max_memory_kib)
        with open(meta_file, "w") as f:
            f.write(f"{orig_verdict}\n{td_index}\n{time_us}\n0\n{rss_kib}\n")

        return _CheckerInvocation(
            args=[
                user_output_file,
                input_file,
                answer_file,
                compiler_name,
                user_code_file,
                "0",
            ],
            stdin_redirect=meta_file,
        )

    def _parse_old_output(
        self, stdout_text: str, stderr_text: str, run_stats: ProcessStats
    ) -> tuple[float, EvaluationOutcome, str]:
        tokens = stdout_text.split()
        if not tokens:
            return 0.0, EvaluationOutcome.WRONG, stderr_text

        try:
            first = int(tokens[0])
        except ValueError:
            return 0.0, EvaluationOutcome.WRONG, stderr_text

        if first != 0:
            return 0.0, EvaluationOutcome.WRONG, stderr_text

        verdict = EvaluationOutcome.ACCEPTED
        score = 1.0
        score_overridden = False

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
                    score = self._normalize_score(raw)
                    score_overridden = True
            elif cmd == "SPECJUDGE_OVERRIDE_VERDICT" and idx < len(tokens):
                verdict_str = tokens[idx]
                idx += 1
                mapped = _TIOJ_VERDICT_TO_OUTCOME.get(verdict_str)
                if mapped is not None:
                    verdict = mapped
                    if not score_overridden:
                        score = 1.0 if verdict is EvaluationOutcome.ACCEPTED else 0.0
            elif cmd == "SPECJUDGE_OVERRIDE_TIME_US" and idx < len(tokens):
                try:
                    time_us = int(tokens[idx])
                except ValueError:
                    break
                idx += 1
                run_stats.cpu_time_sec = time_us / _US_PER_SEC
                run_stats.timer_triggered = False
            elif cmd == "SPECJUDGE_OVERRIDE_VSS_KIB" and idx < len(tokens):
                # ProcessStats does not track VSS, but the integer token must still be validated and consumed.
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
                run_stats.max_memory_upper_bound_kib = 0
            else:
                break

        return score, verdict, stderr_text

    # --- New-style special judge (`specjudge_type: new`, default) ---

    def _build_meta_dict(
        self,
        *,
        stats: EvaluationStats,
        input_file: str,
        answer_file: str,
        user_output_file: str,
        user_code_file: str,
        compiler_name: str,
        td_index: int,
        tempdir_path: str,
    ) -> dict:
        sol_cfg = self.context.config.solution
        output_limit_kib = (
            0
            if sol_cfg.output_limit_mib == resource.RLIM_INFINITY
            else sol_cfg.output_limit_mib * _KIB_PER_MIB
        )
        time_us = _sec_to_us(stats.run_stats.cpu_time_sec)
        real_us = _sec_to_us(stats.run_stats.wall_clock_time_sec)
        rss_kib = max(0, stats.run_stats.max_memory_kib)

        return {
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
            "original_verdict": self._outcome_to_tioj_verdict(
                stats.verdict, is_old=False
            ),
            "current_time_us": time_us,
            "message_type": "",
            "message": "",
            "tempdir": tempdir_path,
            "limits": {
                "time_us": _sec_to_us(sol_cfg.time_limit_sec),
                "vss_kib": 0,
                "rss_kib": sol_cfg.memory_limit_mib * _KIB_PER_MIB,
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

    def _prepare_new_invocation(
        self,
        stats: EvaluationStats,
        codename: str,
        input_file: str,
        answer_file: str,
        user_output_file: str,
        user_code_file: str,
        compiler_name: str,
        td_index: int,
    ) -> _CheckerInvocation:
        assert self.sandbox is not None
        tempdir = self.sandbox.checker.subdir("tmp")
        tempdir.create()

        meta = self._build_meta_dict(
            stats=stats,
            input_file=input_file,
            answer_file=answer_file,
            user_output_file=user_output_file,
            user_code_file=user_code_file,
            compiler_name=compiler_name,
            td_index=td_index,
            tempdir_path=tempdir.path,
        )
        meta_file = self.sandbox.checker.file(f"{codename}.meta.json")
        with open(meta_file, "w") as f:
            json.dump(meta, f)

        env = os.environ.copy()
        env["TMPDIR"] = tempdir.path
        return _CheckerInvocation(args=[meta_file], env=env)

    def _parse_new_output(
        self, stdout_text: str, stderr_text: str, run_stats: ProcessStats
    ) -> tuple[float, EvaluationOutcome, str]:
        try:
            data = json.loads(stdout_text)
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

        if "verdict" in data:
            verdict_val = data["verdict"]
            if not isinstance(verdict_val, str):
                return (
                    0.0,
                    EvaluationOutcome.CHECKER_FAILED,
                    f"TIOJ verdict must be a string, got {type(verdict_val).__name__}",
                )
            mapped = _TIOJ_VERDICT_TO_OUTCOME.get(verdict_val)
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
        if _is_finite_number(score_val):
            score = self._normalize_score(float(score_val))
        elif isinstance(score_val, str):
            try:
                parsed_score = float(score_val)
                if math.isfinite(parsed_score):
                    score = self._normalize_score(parsed_score)
            except ValueError:
                pass

        time_us = data.get("time_us")
        if _is_finite_number(time_us):
            run_stats.cpu_time_sec = int(time_us) / _US_PER_SEC
            run_stats.timer_triggered = False

        rss_kib = data.get("rss_kib")
        if _is_finite_number(rss_kib):
            run_stats.max_memory_kib = int(rss_kib)
            run_stats.max_memory_upper_bound_kib = 0

        reason = ""
        msg_type = data.get("message_type")
        msg = data.get("message")
        if msg_type in ("text", "html") and isinstance(msg, str):
            reason = msg[:_MAX_MESSAGE_LEN]

        return score, verdict, reason
