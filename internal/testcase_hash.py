from collections.abc import Iterable
from dataclasses import dataclass
import hashlib
import json
import os
from typing import Literal

from internal.context import TMTContext

HashIssueCode = Literal["invalid_hash_file", "invalid_summary", "hash_mismatch"]


@dataclass(frozen=True)
class TestcaseHashIssue:
    code: HashIssueCode
    related_file: str
    message: str


def compute_file_sha256(filepath: str) -> str:
    hasher = hashlib.sha256()
    with open(filepath, "rb") as f:
        while chunk := f.read(65536):
            hasher.update(chunk)
    return hasher.hexdigest()


def get_testcase_filenames(
    context: TMTContext, codename: str, extra_exts: Iterable[str]
) -> list[str]:
    exts = [
        context.config.input_extension,
        context.config.output_extension,
    ] + sorted(extra_exts)
    return list(
        dict.fromkeys(context.construct_test_filename(codename, ext) for ext in exts)
    )


def get_expected_testcase_files(context: TMTContext) -> list[str]:
    expected_files: list[str] = []
    for testset in context.recipe.testsets.values():
        for test in testset.testcases:
            codename = test.name
            assert codename is not None
            expected_files.extend(
                get_testcase_filenames(context, codename, testset.extra_file)
            )
    return list(dict.fromkeys(expected_files))


def _load_official_hashes(
    hash_file: str,
) -> tuple[dict[str, str] | None, TestcaseHashIssue | None]:
    if not os.path.isfile(hash_file):
        message = (
            "Testcase hashes path is not a regular file"
            if os.path.lexists(hash_file)
            else "Testcase hashes file does not exist, run tmt gen first"
        )
        return None, TestcaseHashIssue("invalid_hash_file", hash_file, message)

    try:
        with open(hash_file, "r", encoding="utf-8") as f:
            official_hashes = json.load(f)
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as e:
        return None, TestcaseHashIssue(
            "invalid_hash_file", hash_file, f"Invalid hash.json: {e}"
        )

    if not isinstance(official_hashes, dict) or not all(
        isinstance(k, str) and isinstance(v, str) for k, v in official_hashes.items()
    ):
        return None, TestcaseHashIssue(
            "invalid_hash_file",
            hash_file,
            "Invalid hash.json: must be a JSON object mapping filenames to hash strings",
        )

    return official_hashes, None


def _verify_testcase_summary(context: TMTContext) -> TestcaseHashIssue | None:
    summary_file = context.path.testcase_summary
    if not os.path.isfile(summary_file):
        message = (
            "Testcase summary path is not a regular file"
            if os.path.lexists(summary_file)
            else "Testcase summary does not exist, run tmt gen first"
        )
        return TestcaseHashIssue("invalid_summary", summary_file, message)

    try:
        with open(summary_file, "rt", encoding="utf-8") as f:
            summary_test_names = [line.strip() for line in f.readlines()]
    except (OSError, UnicodeDecodeError) as e:
        return TestcaseHashIssue(
            "invalid_summary", summary_file, f"Cannot read testcase summary: {e}"
        )

    if summary_test_names != context.recipe.get_all_test_names():
        return TestcaseHashIssue(
            "invalid_summary",
            summary_file,
            "Testcase summary does not match recipe, run tmt gen to regenerate",
        )
    return None


def _verify_hash_keys(
    hash_file: str, official_hashes: dict[str, str], expected_files: set[str]
) -> list[TestcaseHashIssue]:
    issues: list[TestcaseHashIssue] = []
    official_files = set(official_hashes.keys())

    missing_in_hash_json = sorted(expected_files - official_files)
    if missing_in_hash_json:
        issues.append(
            TestcaseHashIssue(
                "invalid_hash_file",
                hash_file,
                f"Expected testcase files missing in hash.json: {', '.join(missing_in_hash_json)}",
            )
        )

    extra_in_hash_json = sorted(official_files - expected_files)
    if extra_in_hash_json:
        issues.append(
            TestcaseHashIssue(
                "invalid_hash_file",
                hash_file,
                f"Unexpected testcase files in hash.json not in recipe: {', '.join(extra_in_hash_json)}",
            )
        )

    return issues


def _find_unexpected_entries(
    context: TMTContext, expected_files: set[str]
) -> list[TestcaseHashIssue]:
    testcases_dir = context.path.testcases
    allowed_entries = expected_files | {
        os.path.basename(context.path.testcases_hashes),
        os.path.basename(context.path.testcase_summary),
    }
    try:
        entries = os.listdir(testcases_dir)
    except OSError as e:
        return [
            TestcaseHashIssue(
                "hash_mismatch",
                testcases_dir,
                f"Cannot list testcases directory: {e}",
            )
        ]

    return [
        TestcaseHashIssue(
            "hash_mismatch",
            os.path.join(testcases_dir, entry),
            "Unexpected entry in testcases directory",
        )
        for entry in sorted(entries)
        if entry not in allowed_entries
    ]


def _verify_testcase_file(
    filepath: str, expected_digest: str | None
) -> tuple[TestcaseHashIssue | None, str | None]:
    if not os.path.isfile(filepath):
        message = (
            "Testcase path is not a regular file"
            if os.path.lexists(filepath)
            else "Testcase file is missing"
        )
        return TestcaseHashIssue("hash_mismatch", filepath, message), None

    if expected_digest is None:
        return None, None

    try:
        digest = compute_file_sha256(filepath)
    except OSError as e:
        return TestcaseHashIssue(
            "hash_mismatch", filepath, f"Cannot read testcase file: {e}"
        ), None

    if digest != expected_digest:
        return TestcaseHashIssue(
            "hash_mismatch",
            filepath,
            f"Hash mismatch: expected {expected_digest}, found {digest}",
        ), digest

    return None, digest


def verify_existing_testcase_hashes(
    context: TMTContext,
) -> tuple[list[TestcaseHashIssue], dict[str, str]]:
    """
    Verify existing files in testcases/ and testcases/summary against
    testcases/hash.json and the problem recipe.

    Returns (issues, actual_hashes).
    """
    actual_hashes: dict[str, str] = {}

    official_hashes, load_issue = _load_official_hashes(context.path.testcases_hashes)
    if load_issue is not None:
        return [load_issue], actual_hashes
    assert official_hashes is not None

    issues: list[TestcaseHashIssue] = []

    summary_issue = _verify_testcase_summary(context)
    if summary_issue is not None:
        issues.append(summary_issue)

    expected_files = set(get_expected_testcase_files(context))
    issues.extend(
        _verify_hash_keys(
            context.path.testcases_hashes, official_hashes, expected_files
        )
    )
    issues.extend(_find_unexpected_entries(context, expected_files))

    for filename in sorted(expected_files):
        filepath = os.path.join(context.path.testcases, filename)
        file_issue, digest = _verify_testcase_file(
            filepath, official_hashes.get(filename)
        )
        if digest is not None:
            actual_hashes[filename] = digest
        if file_issue is not None:
            issues.append(file_issue)

    return issues, actual_hashes
