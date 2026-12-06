#!/usr/bin/env python3
"""GitHubForge conformance to the forge contract, and gh transport details.

The gh CLI is stubbed at the subprocess boundary (the injected run callable),
so these tests never shell out.
"""


from devloops_lib.forge import GitHubForge  # noqa: E402
from tests.forge_contract import GhStub, ForgeContract  # noqa: E402


class TestGitHubForgeContract(ForgeContract):
    def setup_method(self):
        self.stub = GhStub()
        super().setup_method()

    def make_forge(self):
        return GitHubForge(run=self.stub.run)

    def auth_failure_forge(self):
        return GitHubForge(run=GhStub(auth_ok=False).run)

    def label_edit_commands(self):
        return [a for a in self.stub.args_log if a[:2] == ["issue", "edit"]]


class TestGitHubForgeTransport:
    def setup_method(self):
        self.stub = GhStub()
        self.forge = GitHubForge(run=self.stub.run)

    def test_api_calls_never_pass_repo_flag(self):
        self.forge.list_comments(10)
        self.forge.reopened_at(2)
        api_calls = [a for a in self.stub.args_log if a[0] == "api"]
        assert api_calls
        for cmd in api_calls:
            assert "--repo" not in cmd

    def test_repo_override_plumbs_issue_and_pr_commands(self):
        forge = GitHubForge(run=self.stub.run, repo="other/things")
        forge.list_issues()
        forge.get_pr(10)
        for cmd in self.stub.args_log:
            assert "--repo" in cmd and "other/things" in cmd

    def test_auth_check_never_passes_repo_flag(self):
        forge = GitHubForge(run=self.stub.run, repo="other/things")
        status = forge.auth_check()
        assert status.ok
        assert self.stub.args_log == [["auth", "status"]]

    def test_list_sub_issues_returns_sorted_numbers(self):
        self.stub.sub_issues[1] = [
            {"number": 5, "title": "child b", "state": "CLOSED"},
            {"number": 3, "title": "child a", "state": "OPEN"},
        ]
        assert self.forge.list_sub_issues(1) == [3, 5]
        assert self.forge.list_sub_issues(2) == []

    def test_merge_pr_passes_repo_default_merge_method(self):
        self.stub.default_merge_method = "SQUASH"
        pr = self.forge.get_pr(10)
        self.forge.merge_pr(pr.number, pr.head_sha)
        merge_cmds = [a for a in self.stub.args_log if a[:2] == ["pr", "merge"]]
        assert len(merge_cmds) == 1
        assert "--squash" in merge_cmds[0]

    def test_merge_pr_raises_when_queued_instead_of_merged(self):
        import pytest
        from devloops_lib.forge import ForgeError

        self.stub.queue_merges = True
        pr = self.forge.get_pr(10)
        with pytest.raises(ForgeError, match="did not merge"):
            self.forge.merge_pr(pr.number, pr.head_sha)

    def test_merge_pr_raises_when_already_merged_at_different_head(self):
        import pytest
        from devloops_lib.forge import ForgeError

        pr_raw = self.stub._find_pr(10)
        pr_raw["state"] = "MERGED"
        pr_raw["headRefOid"] = "deadbeef"
        with pytest.raises(ForgeError, match="did not merge"):
            self.forge.merge_pr(10, "different-sha")

    def test_merge_pr_with_repo_passes_positional_repo_to_repo_view(self):
        forge = GitHubForge(run=self.stub.run, repo="o/r")
        pr = forge.get_pr(10)
        forge.merge_pr(pr.number, pr.head_sha)
        repo_views = [a for a in self.stub.args_log if a[:2] == ["repo", "view"]]
        assert repo_views == [["repo", "view", "o/r", "--json", "viewerDefaultMergeMethod"]]

    def test_comments_carry_author_association(self):
        assert [c.association for c in self.forge.list_comments(10)] == ["OWNER"]

