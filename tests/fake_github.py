"""An in-memory stand-in for the parts of GitHub's Git Data API that cloud sync uses (no network)."""

from __future__ import annotations

import base64
import json
import uuid
from datetime import datetime, timezone

from kdp_autopilot.cloud_sync import git_blob_sha

REPO = "owner/kdp-data"


class FakeGitHub:
    def __init__(self, repo: str = REPO, private: bool = True, readme: bool = True):
        self.repo = repo
        self.private = private
        self.blobs: dict[str, bytes] = {}
        self.trees: dict[str, dict[str, str]] = {}
        self.commits: dict[str, dict] = {}
        self.refs: dict[str, str] = {}
        self.calls: list[tuple[str, str]] = []
        self.uploads = 0
        self.fail_next: dict[str, int] = {}  # method -> status to return once
        # method -> (status, headers, message) to return once, with headers (rate limits)
        self.answer_next: dict[str, tuple[int, dict[str, str], str]] = {}
        if readme:
            self.commit_files({"README.md": b"Private data for KDP Autopilot AI\n"}, branch="main")

    # helpers for tests
    def commit_files(self, files: dict[str, bytes], branch: str = "main") -> str:
        entries = {}
        for path, content in files.items():
            sha = git_blob_sha(content)
            self.blobs[sha] = content
            entries[path] = sha
        tree = uuid.uuid4().hex
        self.trees[tree] = entries
        commit = uuid.uuid4().hex
        self.commits[commit] = {"tree": tree, "date": datetime.now(timezone.utc)}
        self.refs[branch] = commit
        return commit

    def files(self, branch: str = "main") -> dict[str, bytes]:
        tree = self.trees[self.commits[self.refs[branch]]["tree"]]
        return {path: self.blobs[sha] for path, sha in tree.items()}

    # the transport
    def __call__(self, method: str, path: str, body: dict | None, raw: bool):
        self.calls.append((method, path))
        if method in self.fail_next:
            return self.fail_next.pop(method), b'{"message": "forced failure"}'
        if method in self.answer_next:
            status, headers, message = self.answer_next.pop(method)
            return status, json.dumps({"message": message}).encode(), headers
        prefix = f"/repos/{self.repo}"
        if not path.startswith(prefix):
            return 404, b'{"message": "Not Found"}'
        rest = path[len(prefix):]
        if rest == "" and method == "GET":
            return self._ok({"full_name": self.repo, "private": self.private})
        if rest.startswith("/git/ref/heads/") and method == "GET":
            branch = rest.removeprefix("/git/ref/heads/")
            if branch not in self.refs:
                return 404, b'{"message": "Not Found"}'
            return self._ok({"object": {"sha": self.refs[branch]}})
        if rest.startswith("/git/commits/") and method == "GET":
            commit = self.commits.get(rest.removeprefix("/git/commits/"))
            if commit is None:
                return 404, b"{}"
            return self._ok({"tree": {"sha": commit["tree"]},
                             "committer": {"date": commit["date"].strftime("%Y-%m-%dT%H:%M:%SZ")}})
        if rest.startswith("/git/trees/") and method == "GET":
            tree = self.trees.get(rest.removeprefix("/git/trees/").split("?")[0])
            if tree is None:
                return 404, b"{}"
            return self._ok({"truncated": False,
                             "tree": [{"path": p, "type": "blob", "sha": s} for p, s in tree.items()]})
        if rest.startswith("/git/blobs/") and method == "GET":
            content = self.blobs.get(rest.removeprefix("/git/blobs/"))
            return (200, content) if content is not None else (404, b"{}")
        if rest == "/git/blobs" and method == "POST":
            content = base64.b64decode(body["content"])
            sha = git_blob_sha(content)
            self.blobs[sha] = content
            self.uploads += 1
            return self._ok({"sha": sha}, 201)
        if rest == "/git/trees" and method == "POST":
            entries = {item["path"]: item["sha"] for item in body["tree"]}
            if any(sha not in self.blobs for sha in entries.values()):
                return 422, b'{"message": "missing blob"}'
            tree = uuid.uuid4().hex
            self.trees[tree] = entries
            return self._ok({"sha": tree}, 201)
        if rest == "/git/commits" and method == "POST":
            commit = uuid.uuid4().hex
            self.commits[commit] = {"tree": body["tree"], "date": datetime.now(timezone.utc),
                                    "message": body["message"], "parents": body["parents"]}
            return self._ok({"sha": commit}, 201)
        if rest.startswith("/git/refs/heads/") and method == "PATCH":
            branch = rest.removeprefix("/git/refs/heads/")
            if branch not in self.refs:
                return 422, b'{"message": "Reference does not exist"}'
            self.refs[branch] = body["sha"]
            return self._ok({"object": {"sha": body["sha"]}})
        if rest == "/git/refs" and method == "POST":
            branch = body["ref"].removeprefix("refs/heads/")
            if branch in self.refs:
                return 422, b'{"message": "Reference already exists"}'
            self.refs[branch] = body["sha"]
            return self._ok({"ref": body["ref"]}, 201)
        if rest.startswith("/git/matching-refs/heads/") and method == "GET":
            prefix = rest.removeprefix("/git/matching-refs/heads/")
            return self._ok([{"ref": f"refs/heads/{b}", "object": {"sha": s}}
                             for b, s in sorted(self.refs.items()) if b.startswith(prefix)])
        return 404, b'{"message": "Not Found"}'

    @staticmethod
    def _ok(data, status: int = 200) -> tuple[int, bytes]:
        return status, json.dumps(data).encode("utf-8")
