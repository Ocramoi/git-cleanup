"""Integration tests for Git repository plumbing and commit-file parsing."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

from cleanup.processor.Git import CleanupError, Git


def _git(repo: Path, *args: str, env: dict[str, str] | None = None) -> str:
    """Run a git command inside ``repo`` and return stripped stdout."""
    merged_env = os.environ.copy()
    if env:
        merged_env.update(env)
    proc = subprocess.run(
        ["git", "-C", str(repo), *args],
        check=True,
        text=True,
        capture_output=True,
        env=merged_env,
    )
    return proc.stdout.strip()


def _commit_file(
    repo: Path,
    filename: str,
    content: str,
    message: str,
    *,
    timestamp: str | None = None,
) -> str:
    """Write ``filename``, commit it, and return the full 40-char commit SHA."""
    target = repo / filename
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content, encoding="utf-8")
    _git(repo, "add", filename)
    env = None
    if timestamp is not None:
        env = {"GIT_AUTHOR_DATE": timestamp, "GIT_COMMITTER_DATE": timestamp}
    _git(repo, "commit", "-m", message, env=env)
    return _git(repo, "rev-parse", "HEAD")


@pytest.fixture
def sample_repo(tmp_path: Path) -> Path:
    """Create an initialized Git repository with a baseline ``master`` commit."""
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-b", "master")
    _git(repo, "config", "user.email", "dev@example.com")
    _git(repo, "config", "user.name", "Developer")
    _commit_file(repo, "README.md", "initial\n", "Initial master commit")
    return repo


def test_rejects_non_git_directory_and_unknown_master(
    tmp_path: Path, sample_repo: Path
) -> None:
    """Invalid repositories and missing base branches raise CleanupError."""
    not_a_repo = tmp_path / "plain_dir"
    not_a_repo.mkdir()

    with pytest.raises(CleanupError, match="Git repository"):
        Git(not_a_repo)

    git = Git(sample_repo)
    with pytest.raises(CleanupError, match="no-such-branch"):
        git.resolve_commit("no-such-branch")


def test_matches_local_and_remote_branches_and_skips_remote_head_symref(
    tmp_path: Path, sample_repo: Path
) -> None:
    """Branch globs match local branches by default, remotes with --remotes or prefix, and skip origin/HEAD."""
    _git(sample_repo, "checkout", "-b", "feat/alpha")
    _commit_file(sample_repo, "alpha.txt", "a\n", "alpha")
    _git(sample_repo, "checkout", "-b", "fix/beta", "master")
    _commit_file(sample_repo, "beta.txt", "b\n", "beta")
    _git(sample_repo, "checkout", "master")

    clone_path = tmp_path / "clone"
    subprocess.run(
        ["git", "clone", str(sample_repo), str(clone_path)],
        check=True,
        text=True,
        capture_output=True,
    )
    # Verify origin/HEAD symbolic ref exists in clone
    symref = _git(clone_path, "symbolic-ref", "refs/remotes/origin/HEAD")
    assert symref.endswith("master")

    clone_git = Git(clone_path)

    # Local-only default does not match un-checked-out origin/feat/alpha
    local_matches, unmatched = clone_git.match_branches(["feat/*", "missing/*"])
    assert local_matches == []
    assert unmatched == ["feat/*", "missing/*"]

    # Explicit remote prefix matches without include_remotes=True
    explicit_remote, unmatched_explicit = clone_git.match_branches(["origin/feat/*"])
    assert explicit_remote == ["refs/remotes/origin/feat/alpha"]
    assert unmatched_explicit == []

    # include_remotes=True matches short patterns against remotes and skips origin/HEAD
    remote_all, unmatched_all = clone_git.match_branches(["*"], include_remotes=True)
    assert "refs/remotes/origin/HEAD" not in remote_all
    assert "refs/remotes/origin/feat/alpha" in remote_all
    assert "refs/remotes/origin/fix/beta" in remote_all
    assert unmatched_all == []


def test_parses_full_git_log_ignoring_hex_words_in_message_bodies(
    tmp_path: Path, sample_repo: Path
) -> None:
    """Full `git log` output extracts only commit headers, ignoring hex-like body words and Merge: lines."""
    _git(sample_repo, "checkout", "-b", "feat/body")
    c1 = _commit_file(
        sample_repo,
        "msg.txt",
        "v1\n",
        "Add parser\n\ndeadbeef1234567 should not be parsed as a commit\ndefaced0 facade12",
    )
    c2 = _commit_file(sample_repo, "msg.txt", "v2\n", "Second change")

    log_file = tmp_path / "full_log.txt"
    log_file.write_text(_git(sample_repo, "log", "master..feat/body"), encoding="utf-8")

    git = Git(sample_repo)
    parsed = git.parse_commit_file(log_file)
    assert parsed == [c2, c1]


def test_parses_oneline_graph_and_raw_sha_files_and_rejects_unknown_commits(
    tmp_path: Path, sample_repo: Path
) -> None:
    """Supports `git log --oneline --graph --decorate`, short SHAs, comments, and errors on bad SHAs."""
    _git(sample_repo, "checkout", "-b", "feat/one")
    c1 = _commit_file(sample_repo, "one.txt", "1\n", "First")
    c2 = _commit_file(sample_repo, "two.txt", "2\n", "Second")

    oneline_file = tmp_path / "oneline.txt"
    oneline_text = _git(sample_repo, "log", "--oneline", "--graph", "--decorate", "master..feat/one")
    oneline_file.write_text(f"# Generated list\n\n{oneline_text}\n", encoding="utf-8")

    git = Git(sample_repo)
    assert git.parse_commit_file(oneline_file) == [c2, c1]

    # Also supports "-" via stdin_text with short SHAs
    stdin_parsed = git.parse_commit_file("-", stdin_text=f"{c1[:8]}\n{c2[:8]}\n")
    assert stdin_parsed == [c1, c2]

    bad_file = tmp_path / "bad.txt"
    bad_file.write_text("deadbeefdeadbeefdeadbeefdeadbeefdeadbeef\n", encoding="utf-8")
    with pytest.raises(CleanupError, match="deadbeef"):
        git.parse_commit_file(bad_file)


def test_collect_included_and_excluded_preserve_topo_order_and_respect_single_file_commits(
    sample_repo: Path,
) -> None:
    """Same-second newest-first file commits sort parent-before-child without pulling unrequested ancestors."""
    master_sha = _git(sample_repo, "rev-parse", "master")
    ts = "2026-06-01T12:00:00+00:00"

    _git(sample_repo, "checkout", "-b", "feat/chain")
    c1 = _commit_file(sample_repo, "f1.txt", "1\n", "c1", timestamp=ts)
    c2 = _commit_file(sample_repo, "f2.txt", "2\n", "c2", timestamp=ts)
    c3 = _commit_file(sample_repo, "f3.txt", "3\n", "c3", timestamp=ts)

    git = Git(sample_repo)

    # Pass newest-first [c3, master_sha, c2] without c1:
    # - master_sha must be stripped (already in master)
    # - c1 must NOT be implicitly pulled in
    # - c2 must come BEFORE c3 even though timestamps are identical and input had c3 first
    included = git.collect_included_commits(
        master_sha=master_sha,
        branch_refs=[],
        file_commits=[c3, master_sha, c2],
    )
    assert included.tolist() == [c2, c3]

    # Similarly, file_commits in collect_excluded_commits must purge ONLY c3, not its ancestor c2
    excluded = git.collect_excluded_commits(
        master_sha=master_sha,
        branch_refs=[],
        file_commits=[c3],
    )
    assert excluded.tolist() == [c3]
    assert c1 not in excluded.tolist()


def test_compute_patch_ids_matches_cherry_picks_and_skips_empty_commits(
    sample_repo: Path,
) -> None:
    """Cherry-picked commits share identical patch-ids while empty commits omit patch-ids."""
    _git(sample_repo, "checkout", "-b", "dirty")
    d1 = _commit_file(sample_repo, "bug.txt", "buggy\n", "Introduce bug")
    _git(sample_repo, "commit", "--allow-empty", "-m", "Empty note")
    d_empty = _git(sample_repo, "rev-parse", "HEAD")

    _git(sample_repo, "checkout", "-b", "healthy", "master")
    h1 = _commit_file(sample_repo, "good.txt", "good\n", "Healthy work")
    _git(sample_repo, "cherry-pick", d1)
    d1_copy = _git(sample_repo, "rev-parse", "HEAD")
    assert d1_copy != d1

    git = Git(sample_repo)
    patch_ids = git.compute_patch_ids([d1, d_empty, h1, d1_copy])

    assert patch_ids[d1] == patch_ids[d1_copy]
    assert patch_ids[h1] != patch_ids[d1]
    assert d_empty not in patch_ids


def test_parses_mixed_full_git_log_and_appended_raw_or_oneline_shas(
    tmp_path: Path, sample_repo: Path
) -> None:
    """Appending `--format=%H` or `--oneline` output after full `git log` keeps all commits."""
    _git(sample_repo, "checkout", "-b", "feat/first", "master")
    c1 = _commit_file(sample_repo, "first.txt", "1\n", "First branch commit")

    _git(sample_repo, "checkout", "-b", "feat/second", "master")
    c2 = _commit_file(sample_repo, "second.txt", "2\n", "Second branch commit")

    _git(sample_repo, "checkout", "-b", "feat/third", "master")
    c3 = _commit_file(sample_repo, "third.txt", "3\n", "Third branch commit")

    mixed_file = tmp_path / "include.log"
    full_part = _git(sample_repo, "log", "master..feat/first")
    raw_part = _git(sample_repo, "log", "--no-merges", "--format=%H", "master..feat/second")
    oneline_part = _git(sample_repo, "log", "--oneline", "master..feat/third")
    mixed_file.write_text(f"{full_part}\n{raw_part}\n{oneline_part}\n", encoding="utf-8")

    git = Git(sample_repo)
    assert git.parse_commit_file(mixed_file) == [c1, c2, c3]


def test_ignores_indented_commit_hex_lines_in_full_git_log_bodies(
    tmp_path: Path, sample_repo: Path
) -> None:
    """Indented body lines starting with `commit <hex>` must never be parsed as headers."""
    _git(sample_repo, "checkout", "-b", "feat/other", "master")
    unwanted_sha = _commit_file(sample_repo, "other.txt", "x\n", "Unrelated commit")

    _git(sample_repo, "checkout", "-b", "feat/main_work", "master")
    wanted_sha = _commit_file(
        sample_repo,
        "work.txt",
        "ok\n",
        f"Fix issue\n\ncommit facade12 triggered failure\ncommit {unwanted_sha} was investigated",
    )

    log_file = tmp_path / "indented_commit_word.log"
    log_file.write_text(_git(sample_repo, "log", "master..feat/main_work"), encoding="utf-8")

    git = Git(sample_repo)
    assert git.parse_commit_file(log_file) == [wanted_sha]


def test_parses_commit_file_with_utf8_bom_and_latin1_bytes(
    tmp_path: Path, sample_repo: Path
) -> None:
    """Files starting with UTF-8 BOM and containing legacy Latin-1 message bytes parse cleanly."""
    _git(sample_repo, "checkout", "-b", "feat/encoding", "master")
    c1 = _commit_file(sample_repo, "enc1.txt", "1\n", "First commit")
    c2 = _commit_file(sample_repo, "enc2.txt", "2\n", "Second commit")

    raw_bytes = (
        b"\xef\xbb\xbf"
        + f"commit {c2}\nAuthor: Jos\xe9 <jose@example.com>\n\n    Caf\xe9 update\n\n".encode(
            "latin-1"
        )
        + f"commit {c1}\nAuthor: Ana <ana@example.com>\n\n    Initial\n".encode("utf-8")
    )
    bom_latin1_file = tmp_path / "latin1.log"
    bom_latin1_file.write_bytes(raw_bytes)

    git = Git(sample_repo)
    assert git.parse_commit_file(bom_latin1_file) == [c2, c1]


def test_ignores_inherited_git_dir_env_and_handles_tag_ref_disambiguation(
    tmp_path: Path, sample_repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`Git(repo_path)` ignores `GIT_DIR` env overrides and matches remotes even when tags collide."""
    _git(sample_repo, "checkout", "-b", "feat/alpha", "master")
    alpha_sha = _commit_file(sample_repo, "alpha.txt", "a\n", "alpha")
    _git(sample_repo, "checkout", "master")

    other_repo = tmp_path / "other_repo"
    other_repo.mkdir()
    _git(other_repo, "init", "-b", "master")
    _git(other_repo, "config", "user.email", "o@example.com")
    _git(other_repo, "config", "user.name", "Other")
    _commit_file(other_repo, "other.txt", "o\n", "other")

    clone_path = tmp_path / "clone_collision"
    subprocess.run(
        ["git", "clone", str(sample_repo), str(clone_path)],
        check=True,
        text=True,
        capture_output=True,
    )
    # Create colliding tag `origin/feat/alpha` so `%(refname:short)` would become `remotes/origin/feat/alpha`
    _git(clone_path, "tag", "origin/feat/alpha", "HEAD")

    monkeypatch.setenv("GIT_DIR", str(other_repo / ".git"))
    monkeypatch.setenv("GIT_WORK_TREE", str(other_repo))

    clone_git = Git(clone_path)
    matched, unmatched = clone_git.match_branches(["feat/*"], include_remotes=True)
    assert matched == ["refs/remotes/origin/feat/alpha"]
    assert unmatched == []
    assert clone_git.resolve_commit("refs/remotes/origin/feat/alpha") == alpha_sha

