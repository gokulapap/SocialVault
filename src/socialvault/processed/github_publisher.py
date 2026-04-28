"""Optional GitHub publisher.

Pushes the processed markdown tree (and `index.json`) to a target GitHub
repo on a schedule. The publisher reads the storage backend and writes
through `git`/`PyGithub`. Heavy dependencies are deferred so the import
of this module never breaks the core pipeline.
"""
from __future__ import annotations

from typing import Iterable

from ..logging import get_logger
from ..storage.base import StorageBackend

log = get_logger(__name__)


class GitHubPublisher:
    def __init__(self, storage: StorageBackend, repo: str, branch: str = "main") -> None:
        self.storage = storage
        self.repo = repo
        self.branch = branch

    def publish(self, paths: Iterable[str]) -> int:
        """Push the listed paths to GitHub. Returns the number of files
        committed. Implementation is intentionally pluggable — call sites
        below can swap to PyGithub once the user provides credentials.
        """
        try:
            from github import Github, InputGitTreeElement  # type: ignore
        except ImportError:  # pragma: no cover
            log.warning("github_publisher.skip", reason="PyGithub not installed")
            return 0

        from ..config import get_settings

        token = get_settings().github_token
        if not token:
            log.warning("github_publisher.skip", reason="GITHUB_TOKEN unset")
            return 0

        gh = Github(token)
        repo = gh.get_repo(self.repo)
        sha = repo.get_branch(self.branch).commit.sha
        base_tree = repo.get_git_tree(sha)
        elements: list = []
        n = 0
        for p in paths:
            try:
                blob = repo.create_git_blob(self.storage.get(p).decode("utf-8"), "utf-8")
            except Exception as e:  # noqa: BLE001
                log.warning("github_publisher.blob_failed", path=p, err=str(e))
                continue
            elements.append(InputGitTreeElement(path=p, mode="100644", type="blob", sha=blob.sha))
            n += 1
        if not elements:
            return 0
        tree = repo.create_git_tree(elements, base_tree)
        parent = repo.get_git_commit(sha)
        commit = repo.create_git_commit(
            "socialvault: publish processed records", tree, [parent]
        )
        repo.get_git_ref(f"heads/{self.branch}").edit(commit.sha)
        log.info("github_publisher.commit", sha=commit.sha, files=n)
        return n
