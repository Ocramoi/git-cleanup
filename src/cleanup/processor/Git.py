"""Git plumbing and commit-file parsing utilities for ``cleanup``."""

from __future__ import annotations

import os
import re
import subprocess
import threading
from collections.abc import Sequence
from dataclasses import dataclass
from fnmatch import fnmatchcase
from pathlib import Path
from typing import IO

import numpy as np

from cleanup.processor.Set import Set, StrArray

_ANSI_ESCAPE_RE: re.Pattern[str] = re.compile(r"\x1b\[[0-9;]*[a-zA-Z]")
# Standard `git log` starts `commit <sha>` at column 0; `git log --graph` prefixes a `*` node.
_FULL_LOG_COMMIT_RE: re.Pattern[str] = re.compile(
    r"^(?:[|\\/_\-.\s]*\*[|\\/_\-.\s]*)?commit\s+([0-9a-fA-F]{7,40})(?:\s|\(|$)"
)
# Appended `--format=%H` or `--oneline` lines after a full `git log` block start at col 0 or after `*`.
_COL0_OR_STAR_SHA_RE: re.Pattern[str] = re.compile(
    r"^(?:[|\\/_\-.\s]*\*[|\\/_\-.\s]+)?([0-9a-fA-F]{7,40})(?:\s|\(|$)"
)
_GRAPH_ONLY_LINE_RE: re.Pattern[str] = re.compile(r"^[|*/\\_\-.\s]+$")
_ONELINE_COMMIT_RE: re.Pattern[str] = re.compile(
    r"^[|*/\\_\-.\s]*([0-9a-fA-F]{7,40})(?:\s|\(|$)"
)

_GIT_REPO_ENV_VARS: tuple[str, ...] = (
    "GIT_DIR",
    "GIT_WORK_TREE",
    "GIT_INDEX_FILE",
    "GIT_OBJECT_DIRECTORY",
    "GIT_ALTERNATE_OBJECT_DIRECTORIES",
    "GIT_COMMON_DIR",
)


def _sanitized_git_env() -> dict[str, str]:
    """Return an environment dictionary isolated from inherited repo-override Git vars."""
    env = os.environ.copy()
    for key in _GIT_REPO_ENV_VARS:
        env.pop(key, None)
    env["LC_ALL"] = "C"
    return env


class CleanupError(Exception):
    """Raised when repository validation, Git plumbing, or file parsing fails."""


@dataclass(frozen=True, slots=True)
class _BranchRef:
    """Internal representation of a local or remote-tracking Git branch reference."""

    full_name: str
    short_name: str
    remote: str | None = None
    name_without_remote: str | None = None


class Git:
    """Typed wrapper around Git plumbing commands for commit discovery and filtering."""

    repository_path: str
    repo_path: Path

    def __init__(self, repo_path: str | Path = ".") -> None:
        """Initialize and validate a Git repository target.

        Args:
            repo_path: Filesystem path to the Git working tree or bare repository.

        Raises:
            CleanupError: If ``repo_path`` does not exist or is not a valid Git repository.
        """
        resolved = Path(repo_path).expanduser().resolve()
        if not resolved.exists():
            raise CleanupError(f"Repository path does not exist: '{repo_path}'")

        self.repo_path = resolved
        self.repository_path = str(resolved)

        try:
            self._run_git(["rev-parse", "--git-dir"])
        except CleanupError as exc:
            raise CleanupError(f"Not a valid Git repository: '{repo_path}'") from exc

    def _run_git(self, args: Sequence[str], *, stdin_text: str | None = None) -> str:
        """Execute a ``git`` subcommand inside ``repository_path`` and return stdout."""
        env = _sanitized_git_env()
        try:
            proc = subprocess.run(
                ["git", "-C", self.repository_path, *args],
                input=stdin_text,
                text=True,
                encoding="utf-8",
                errors="replace",
                capture_output=True,
                check=False,
                env=env,
            )
        except FileNotFoundError as exc:
            raise CleanupError("The 'git' executable was not found in PATH.") from exc

        if proc.returncode != 0:
            detail = proc.stderr.strip() or proc.stdout.strip() or f"exit code {proc.returncode}"
            raise CleanupError(f"Git command failed ({' '.join(args[:3])}): {detail}")

        return proc.stdout

    def resolve_commit(self, rev: str) -> str:
        """Resolve a branch, tag, or abbreviated hash to its 40-character commit SHA.

        Args:
            rev: Revision specifier (e.g., ``"master"``, ``"origin/main"``, ``"a1b2c3d"``).

        Returns:
            Full 40-character commit SHA.

        Raises:
            CleanupError: If ``rev`` cannot be resolved to an existing commit object.
        """
        cleaned = rev.strip()
        if not cleaned:
            raise CleanupError("Revision name cannot be empty.")

        try:
            out = self._run_git(
                ["rev-parse", "--verify", "--quiet", "--end-of-options", f"{cleaned}^{{commit}}"]
            )
        except CleanupError as exc:
            raise CleanupError(
                f"Unknown revision or branch '{cleaned}' in '{self.repository_path}'."
            ) from exc

        return out.strip()

    def _list_remotes(self) -> set[str]:
        """Return configured remote names (e.g., ``{'origin'}``)."""
        out = self._run_git(["remote"])
        return {line.strip() for line in out.splitlines() if line.strip()}

    def _list_branch_refs(self) -> tuple[list[_BranchRef], list[_BranchRef], set[str]]:
        """Return ``(local_refs, remote_refs, remote_names)``, skipping symbolic refs."""
        remotes = self._list_remotes()
        sorted_remotes = sorted(remotes, key=len, reverse=True)

        local_out = self._run_git(
            ["for-each-ref", "--format=%(refname)\t%(refname:lstrip=2)\t%(symref)", "refs/heads"]
        )
        local_refs: list[_BranchRef] = []
        for line in local_out.splitlines():
            if not line:
                continue
            full_name, short_name, symref = line.split("\t")
            if symref:
                continue
            local_refs.append(_BranchRef(full_name=full_name, short_name=short_name))

        remote_out = self._run_git(
            ["for-each-ref", "--format=%(refname)\t%(refname:lstrip=2)\t%(symref)", "refs/remotes"]
        )
        remote_refs: list[_BranchRef] = []
        for line in remote_out.splitlines():
            if not line:
                continue
            full_name, short_name, symref = line.split("\t")
            if symref or short_name in remotes:
                continue

            matched_remote: str | None = None
            without_remote: str | None = None
            for remote in sorted_remotes:
                prefix = f"{remote}/"
                if short_name.startswith(prefix):
                    matched_remote = remote
                    without_remote = short_name[len(prefix) :]
                    break
            if matched_remote is None and "/" in short_name:
                matched_remote, without_remote = short_name.split("/", 1)

            if without_remote == "HEAD":
                continue

            remote_refs.append(
                _BranchRef(
                    full_name=full_name,
                    short_name=short_name,
                    remote=matched_remote,
                    name_without_remote=without_remote,
                )
            )

        return local_refs, remote_refs, remotes

    def match_branches(
        self,
        patterns: Sequence[str],
        *,
        include_remotes: bool = False,
    ) -> tuple[list[str], list[str]]:
        """Match shell-style glob patterns against repository branches.

        Local branches (``refs/heads/*``) are always searched. Remote-tracking branches
        (``refs/remotes/*``, excluding symbolic refs such as ``origin/HEAD``) are searched
        when ``include_remotes=True`` or when a pattern explicitly starts with
        ``refs/remotes/`` or ``<remote>/``.

        Args:
            patterns: Glob patterns such as ``"feat/*"``, ``"*"``, or ``"origin/release-*"``.
            include_remotes: Whether unprefixed patterns should also match remote branches.

        Returns:
            Tuple of ``(matched_full_refnames, unmatched_patterns)``.
        """
        if not patterns:
            return [], []

        local_refs, remote_refs, remotes = self._list_branch_refs()
        matched_set: set[str] = set()
        ordered_matches: list[str] = []
        unmatched_patterns: list[str] = []

        for pattern in patterns:
            pattern_matched = False

            for ref in local_refs:
                if fnmatchcase(ref.short_name, pattern) or fnmatchcase(ref.full_name, pattern):
                    pattern_matched = True
                    if ref.full_name not in matched_set:
                        matched_set.add(ref.full_name)
                        ordered_matches.append(ref.full_name)

            explicit_remote = pattern.startswith("refs/remotes/") or any(
                pattern == remote or pattern.startswith(f"{remote}/") for remote in remotes
            )
            if include_remotes or explicit_remote:
                for ref in remote_refs:
                    names_to_check = [ref.short_name, ref.full_name]
                    if include_remotes and ref.name_without_remote is not None:
                        names_to_check.append(ref.name_without_remote)
                    if any(fnmatchcase(candidate, pattern) for candidate in names_to_check):
                        pattern_matched = True
                        if ref.full_name not in matched_set:
                            matched_set.add(ref.full_name)
                            ordered_matches.append(ref.full_name)

            if not pattern_matched:
                unmatched_patterns.append(pattern)

        return ordered_matches, unmatched_patterns

    def parse_commit_file(
        self,
        path: str | Path,
        *,
        stdin_text: str | None = None,
    ) -> list[str]:
        """Extract and resolve commit SHAs from a ``git log`` or raw commit-list file.

        Automatically supports:
        - Standard ``git log`` output (``commit <sha>`` headers, ignoring message bodies),
        - ``git log --oneline`` (with or without ``--graph`` and ``--decorate``),
        - Plain SHA lists from ``git rev-list`` or ``git log --format=%H`` (with ``#`` comments),
        - Mixed files combining full ``git log`` entries with appended ``--oneline`` or raw SHAs.

        Args:
            path: Path to the commit list file, or ``"-"`` when supplying ``stdin_text``.
            stdin_text: Pre-read standard input content when ``path == "-"``.

        Returns:
            List of resolved 40-character commit SHAs in file order.

        Raises:
            CleanupError: If the file cannot be read, contains malformed lines, or
                references commits missing from the repository.
        """
        source_label = "<stdin>" if str(path) == "-" else str(path)
        if str(path) == "-":
            if stdin_text is None:
                raise CleanupError("stdin_text must be provided when reading commit list from '-'.")
            raw_content = stdin_text.removeprefix("\ufeff")
        else:
            file_path = Path(path).expanduser()
            try:
                raw_content = file_path.read_text(encoding="utf-8-sig", errors="replace")
            except OSError as exc:
                raise CleanupError(f"Could not read commit file '{source_label}': {exc}") from exc

        clean_content = _ANSI_ESCAPE_RE.sub("", raw_content)
        lines = clean_content.splitlines()

        tokens: list[str] = []
        in_full_log_entry = False

        for line_no, line in enumerate(lines, start=1):
            header_match = _FULL_LOG_COMMIT_RE.match(line)
            if header_match is not None:
                tokens.append(header_match.group(1))
                in_full_log_entry = True
                continue

            if in_full_log_entry:
                # An unindented col-0 SHA or `* <sha>` graph node starts an appended raw/oneline block.
                appended_match = _COL0_OR_STAR_SHA_RE.match(line)
                if appended_match is not None:
                    tokens.append(appended_match.group(1))
                    in_full_log_entry = False
                # Otherwise skip full `git log` metadata headers, blank lines, and 4-space body lines.
                continue

            stripped = line.strip()
            if not stripped or stripped.startswith("#") or _GRAPH_ONLY_LINE_RE.match(stripped):
                continue

            oneline_match = _ONELINE_COMMIT_RE.match(line)
            if oneline_match is None:
                raise CleanupError(
                    f"Unrecognized commit entry in '{source_label}' at line {line_no}: "
                    f"{stripped!r}"
                )
            tokens.append(oneline_match.group(1))

        if not tokens:
            return []

        return self._batch_resolve_commits(tokens, source_label=source_label)

    def _batch_resolve_commits(
        self,
        revs: Sequence[str],
        *,
        source_label: str,
    ) -> list[str]:
        """Resolve abbreviated or full commit hashes in a single ``git cat-file`` batch call."""
        query = "".join(f"{rev}^{{commit}}\n" for rev in revs)
        out = self._run_git(
            ["cat-file", "--batch-check=%(objectname) %(objecttype)"],
            stdin_text=query,
        )
        out_lines = out.splitlines()
        if len(out_lines) != len(revs):
            raise CleanupError(
                f"Unexpected git cat-file output length ({len(out_lines)} vs {len(revs)}) "
                f"while resolving '{source_label}'."
            )

        resolved: list[str] = []
        for original_rev, line in zip(revs, out_lines, strict=True):
            parts = line.split()
            if len(parts) != 2 or parts[1] != "commit":
                raise CleanupError(
                    f"Commit '{original_rev}' from '{source_label}' was not found in "
                    f"repository '{self.repository_path}'."
                )
            resolved.append(parts[0])
        return resolved

    def _rev_list_ahead_of_master(
        self,
        master_sha: str,
        tips: Sequence[str],
        *,
        topo_reverse: bool,
    ) -> StrArray:
        """Run ``git rev-list --no-merges ^<master_sha> --stdin`` for ``tips``."""
        if not tips:
            return np.array([], dtype=np.str_)

        cmd: list[str] = ["rev-list", "--no-merges"]
        if topo_reverse:
            cmd.extend(["--topo-order", "--reverse"])
        cmd.extend([f"^{master_sha}", "--stdin"])

        stdin_payload = "\n".join(tips) + "\n"
        out = self._run_git(cmd, stdin_text=stdin_payload)
        shas = [line for line in out.splitlines() if line]
        return np.asarray(shas, dtype=np.str_)

    def collect_included_commits(
        self,
        master_sha: str,
        branch_refs: Sequence[str],
        file_commits: Sequence[str],
    ) -> StrArray:
        """Collect non-merge candidate commits ahead of ``master_sha`` in topological order.

        Commits from ``branch_refs`` include all non-merge commits reachable from those
        branches and not in ``master_sha``. Commits from ``file_commits`` include only the
        explicitly listed non-merge commits not yet in ``master_sha`` (without implicitly
        pulling in unlisted ancestors), ordered parent-before-child alongside ``branch_refs``.

        Args:
            master_sha: Resolved 40-char SHA of the base branch.
            branch_refs: Included branch ref names.
            file_commits: Resolved 40-char SHAs parsed from ``--file-include`` inputs.

        Returns:
            1D ``np.str_`` array of candidate commit SHAs in oldest-first topological order.
        """
        if not branch_refs and not file_commits:
            return np.array([], dtype=np.str_)

        if not file_commits:
            return self._rev_list_ahead_of_master(master_sha, branch_refs, topo_reverse=True)

        universe = self._rev_list_ahead_of_master(
            master_sha,
            [*branch_refs, *file_commits],
            topo_reverse=True,
        )
        if universe.size == 0:
            return universe

        file_arr = np.asarray(file_commits, dtype=np.str_)
        if not branch_refs:
            return universe[np.isin(universe, file_arr)]

        branch_commits = self._rev_list_ahead_of_master(
            master_sha,
            branch_refs,
            topo_reverse=False,
        )
        allowed = np.concatenate([branch_commits, file_arr])
        return universe[np.isin(universe, allowed)]

    def collect_excluded_commits(
        self,
        master_sha: str,
        branch_refs: Sequence[str],
        file_commits: Sequence[str],
    ) -> StrArray:
        """Collect unique non-merge commits ahead of ``master_sha`` that must be purged.

        Commits from ``branch_refs`` include every non-merge commit on those dirty branches
        ahead of ``master_sha``. Commits from ``file_commits`` include only the listed
        commits not yet in ``master_sha`` (preserving any healthy ancestor commits).

        Args:
            master_sha: Resolved 40-char SHA of the base branch.
            branch_refs: Excluded/purged branch ref names.
            file_commits: Resolved 40-char SHAs parsed from ``--file-exclude`` inputs.

        Returns:
            Deduplicated 1D ``np.str_`` array of commit SHAs to purge.
        """
        arrays: list[StrArray] = []

        if branch_refs:
            arrays.append(
                self._rev_list_ahead_of_master(master_sha, branch_refs, topo_reverse=False)
            )

        if file_commits:
            file_universe = self._rev_list_ahead_of_master(
                master_sha,
                file_commits,
                topo_reverse=False,
            )
            file_arr = np.asarray(file_commits, dtype=np.str_)
            if file_universe.size > 0:
                arrays.append(file_universe[np.isin(file_universe, file_arr)])

        if not arrays:
            return np.array([], dtype=np.str_)

        combined = np.concatenate(arrays)
        return Set.deduplicate_preserving_order(combined)

    def compute_patch_ids(self, commits: Sequence[str] | StrArray) -> dict[str, str]:
        """Compute ``git patch-id --stable`` digests for ``commits`` via an OS pipe.

        Streams ``git diff-tree -p --root --no-ext-diff --no-textconv --no-color --stdin``
        directly into ``git patch-id --stable`` so diffs are never buffered in Python memory.
        Empty commits (e.g., ``--allow-empty``) produce no diff and are omitted from the
        returned mapping.

        Args:
            commits: Sequence or 1D array of 40-char commit SHAs.

        Returns:
            Mapping of ``{commit_sha: patch_id}`` for commits with non-empty diffs.
        """
        unique_commits = Set.deduplicate_preserving_order(commits)
        if unique_commits.size == 0:
            return {}

        env = _sanitized_git_env()

        diff_cmd = [
            "git",
            "-C",
            self.repository_path,
            "diff-tree",
            "-p",
            "--root",
            "--no-ext-diff",
            "--no-textconv",
            "--no-color",
            "--stdin",
        ]
        patch_id_cmd = [
            "git",
            "-C",
            self.repository_path,
            "patch-id",
            "--stable",
        ]

        try:
            diff_proc = subprocess.Popen(
                diff_cmd,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                env=env,
            )
        except FileNotFoundError as exc:
            raise CleanupError("The 'git' executable was not found in PATH.") from exc

        try:
            patch_proc = subprocess.Popen(
                patch_id_cmd,
                stdin=diff_proc.stdout,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                errors="replace",
                env=env,
            )
        except OSError as exc:
            diff_proc.kill()
            diff_proc.wait()
            raise CleanupError(f"Failed to launch git patch-id: {exc}") from exc

        if diff_proc.stdout is not None:
            diff_proc.stdout.close()

        payload = ("\n".join(unique_commits.tolist()) + "\n").encode("utf-8")

        def _feed_commits(pipe: IO[bytes] | None) -> None:
            if pipe is None:
                return
            try:
                pipe.write(payload)
            except BrokenPipeError:
                pass
            finally:
                pipe.close()

        diff_stderr_chunks: list[bytes] = []

        def _drain_stderr(pipe: IO[bytes] | None) -> None:
            if pipe is None:
                return
            try:
                diff_stderr_chunks.append(pipe.read())
            finally:
                pipe.close()

        writer = threading.Thread(target=_feed_commits, args=(diff_proc.stdin,), daemon=True)
        stderr_reader = threading.Thread(
            target=_drain_stderr, args=(diff_proc.stderr,), daemon=True
        )
        writer.start()
        stderr_reader.start()

        patch_stdout, patch_stderr = patch_proc.communicate()
        diff_rc = diff_proc.wait()
        writer.join()
        stderr_reader.join()

        if diff_rc != 0:
            detail = b"".join(diff_stderr_chunks).decode("utf-8", errors="replace").strip()
            raise CleanupError(f"git diff-tree failed while computing patch IDs: {detail}")
        if patch_proc.returncode != 0:
            raise CleanupError(
                f"git patch-id failed while computing patch IDs: {patch_stderr.strip()}"
            )

        mapping: dict[str, str] = {}
        for line in patch_stdout.splitlines():
            parts = line.split()
            if len(parts) >= 2:
                patch_id, commit_sha = parts[0], parts[1]
                mapping[commit_sha] = patch_id

        return mapping
