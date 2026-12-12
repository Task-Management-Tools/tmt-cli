from internal.testcase_hash import verify_existing_testcase_hashes
from .verifier import TMTVerifyIssueType, Verifier


class HashVerifier(Verifier):
    name = "hash"
    registered_issue_code = {
        "invalid_hash_file": TMTVerifyIssueType.ERROR,
        "invalid_summary": TMTVerifyIssueType.ERROR,
        "hash_mismatch": TMTVerifyIssueType.ERROR,
    }

    def verify(self):
        for issue in verify_existing_testcase_hashes(self.context):
            self.add_issue(issue.code, issue.related_file, issue.message)
