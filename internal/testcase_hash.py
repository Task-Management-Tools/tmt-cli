from collections.abc import Iterator, Mapping
from dataclasses import dataclass
import hashlib
import json
import os
from typing import BinaryIO, Literal, TextIO

from internal.context import TMTContext

HashIssueCode = Literal["invalid_hash_file", "invalid_summary", "hash_mismatch"]


@dataclass(frozen=True)
class TestcaseHashIssue:
    code: HashIssueCode
    related_file: str
    message: str


def compute_sha256(fp: BinaryIO) -> str:
    hasher = hashlib.sha256()
    while chunk := fp.read(65536):
        hasher.update(chunk)
    return hasher.hexdigest()


def load_testcase_hashes(fp: TextIO) -> dict[str, str]:
    hashes = json.load(fp)
    if not isinstance(hashes, dict) or not all(
        isinstance(k, str) and isinstance(v, str) for k, v in hashes.items()
    ):
        raise ValueError("must be a JSON object mapping filenames to hash strings")
    return hashes


def dump_testcase_hashes(hashes: Mapping[str, str], fp: TextIO) -> None:
    json.dump(dict(hashes), fp, sort_keys=True, indent=4)
    fp.write("\n")


def find_duplicate_input_hashes(
    hashes: Mapping[str, str], input_extension: str
) -> dict[str, list[str]]:
    input_hashes: dict[str, list[str]] = {}
    for filename, digest in hashes.items():
        if filename.endswith(input_extension):
            input_hashes.setdefault(digest, []).append(filename)
    return {digest: files for digest, files in input_hashes.items() if len(files) > 1}


def _load_official_hashes(hash_file: str) -> dict[str, str] | TestcaseHashIssue:
    if not os.path.isfile(hash_file):
        message = (
            "Testcase hashes path is not a regular file"
            if os.path.lexists(hash_file)
            else "Testcase hashes file does not exist, run tmt gen first"
        )
        return TestcaseHashIssue("invalid_hash_file", hash_file, message)

    try:
        with open(hash_file, "r", encoding="utf-8") as f:
            return load_testcase_hashes(f)
    except (OSError, UnicodeDecodeError, ValueError) as e:
        return TestcaseHashIssue(
            "invalid_hash_file", hash_file, f"Invalid hash.json: {e}"
        )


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
) -> Iterator[TestcaseHashIssue]:
    official_files = set(official_hashes.keys())

    missing_in_hash_json = sorted(expected_files - official_files)
    if missing_in_hash_json:
        yield TestcaseHashIssue(
            "invalid_hash_file",
            hash_file,
            f"Expected testcase files missing in hash.json: {', '.join(missing_in_hash_json)}",
        )

    extra_in_hash_json = sorted(official_files - expected_files)
    if extra_in_hash_json:
        yield TestcaseHashIssue(
            "invalid_hash_file",
            hash_file,
            f"Unexpected testcase files in hash.json not in recipe: {', '.join(extra_in_hash_json)}",
        )


def _find_unexpected_entries(
    context: TMTContext, expected_files: set[str]
) -> Iterator[TestcaseHashIssue]:
    testcases_dir = context.path.testcases
    allowed_entries = expected_files | {
        os.path.basename(context.path.testcases_hashes),
        os.path.basename(context.path.testcase_summary),
    }
    try:
        entries = os.listdir(testcases_dir)
    except OSError as e:
        yield TestcaseHashIssue(
            "hash_mismatch",
            testcases_dir,
            f"Cannot list testcases directory: {e}",
        )
        return

    for entry in sorted(entries):
        if entry not in allowed_entries:
            yield TestcaseHashIssue(
                "hash_mismatch",
                os.path.join(testcases_dir, entry),
                "Unexpected entry in testcases directory",
            )


def _verify_testcase_file(
    filepath: str, expected_digest: str | None
) -> TestcaseHashIssue | None:
    if not os.path.isfile(filepath):
        message = (
            "Testcase path is not a regular file"
            if os.path.lexists(filepath)
            else "Testcase file is missing"
        )
        return TestcaseHashIssue("hash_mismatch", filepath, message)

    if expected_digest is None:
        return None

    try:
        with open(filepath, "rb") as f:
            digest = compute_sha256(f)
    except OSError as e:
        return TestcaseHashIssue(
            "hash_mismatch", filepath, f"Cannot read testcase file: {e}"
        )

    if digest != expected_digest:
        return TestcaseHashIssue(
            "hash_mismatch",
            filepath,
            f"Hash mismatch: expected {expected_digest}, found {digest}",
        )

    return None


def verify_existing_testcase_hashes(
    context: TMTContext,
) -> Iterator[TestcaseHashIssue]:
    """
    Verify existing files in testcases/ and testcases/summary against
    testcases/hash.json and the problem recipe.
    """
    official_hashes = _load_official_hashes(context.path.testcases_hashes)
    if isinstance(official_hashes, TestcaseHashIssue):
        yield official_hashes
        return

    summary_issue = _verify_testcase_summary(context)
    if summary_issue is not None:
        yield summary_issue

    expected_files = set(context.get_all_testcase_filenames())
    yield from _verify_hash_keys(
        context.path.testcases_hashes, official_hashes, expected_files
    )
    yield from _find_unexpected_entries(context, expected_files)

    for filename in sorted(expected_files):
        filepath = os.path.join(context.path.testcases, filename)
        file_issue = _verify_testcase_file(filepath, official_hashes.get(filename))
        if file_issue is not None:
            yield file_issue
