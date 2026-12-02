"""End-to-end CLI tests for ``cleanup``, including real ``git cherry-pick`` replay."""

from __future__ import annotations

import io
import subprocess
from pathlib import Path

import pytest

from cleanup import build_parser, run


def _git(repo: Path, *args: str) -> str:
    """Execute a git command inside ``repo`` and return stripped stdout."""
    proc = subprocess.run(
        ["git", "-C", str(repo), *args],
        check=True,
        text=True,
        capture_output=True,
    )
    return proc.stdout.strip()


def _commit_file(repo: Path, filename: str, content: str, message: str) -> str:
    """Write ``filename``, stage and commit it, and return its 40-char SHA."""
    target = repo / filename
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content, encoding="utf-8")
    _git(repo, "add", filename)
    _git(repo, "commit", "-m", message)
    return _git(repo, "rev-parse", "HEAD")


@pytest.fixture
def abcd_repo(tmp_path: Path) -> dict[str, object]:
    """Build the canonical ``master`` + ``a``, ``b``, ``c``, ``d`` branch graph.

    Graph topology:
    - ``master``: initial commit (``base.txt``)
    - ``d`` (dirty branch): ``master -> d1 -> d2``
    - ``a`` (healthy from master): ``master -> a1 -> a2`` (``a2`` edits ``a1.txt``)
    - ``b`` (created from ``d1``): ``master -> d1 -> b1 -> b2`` (``b2`` edits ``b1.txt``)
    - ``c`` (created from master, merged ``d``): ``master -> c1 -> M_cd(c1, d2) -> c2``
    """
    repo = tmp_path / "abcd_repo"
    repo.mkdir()
    _git(repo, "init", "-b", "master")
    _git(repo, "config", "user.email", "dev@example.com")
    _git(repo, "config", "user.name", "Developer")
    m0 = _commit_file(repo, "base.txt", "base\n", "m0: base")

    # Dirty branch d
    _git(repo, "checkout", "-b", "d", "master")
    d1 = _commit_file(repo, "dirty1.txt", "bad 1\n", "d1: dirty one")
    d2 = _commit_file(repo, "dirty2.txt", "bad 2\n", "d2: dirty two")

    # Healthy branch a from master (sequential edits to same file test parent->child order)
    _git(repo, "checkout", "-b", "a", "master")
    a1 = _commit_file(repo, "a.txt", "line 1\n", "a1: create a.txt")
    a2 = _commit_file(repo, "a.txt", "line 1\nline 2\n", "a2: append to a.txt")

    # Branch b created from d1 (contains d1 from d plus healthy b1 -> b2)
    _git(repo, "checkout", "-b", "b", d1)
    b1 = _commit_file(repo, "b.txt", "b step 1\n", "b1: create b.txt")
    b2 = _commit_file(repo, "b.txt", "b step 1\nb step 2\n", "b2: update b.txt")

    # Branch c created from master, merged with d, then continued with c2
    _git(repo, "checkout", "-b", "c", "master")
    c1 = _commit_file(repo, "c.txt", "c step 1\n", "c1: create c.txt")
    _git(repo, "merge", "--no-ff", "d", "-m", "Merge dirty branch d into c")
    m_cd = _git(repo, "rev-parse", "HEAD")
    c2 = _commit_file(repo, "c.txt", "c step 1\nc step 2\n", "c2: update c.txt after merge")

    _git(repo, "checkout", "master")

    return {
        "repo": repo,
        "m0": m0,
        "d1": d1,
        "d2": d2,
        "a1": a1,
        "a2": a2,
        "b1": b1,
        "b2": b2,
        "c1": c1,
        "m_cd": m_cd,
        "c2": c2,
    }


def test_abcd_scenario_filters_dirty_and_merges_and_cherry_picks_cleanly(
    abcd_repo: dict[str, object],
) -> None:
    """Output from a/b/c/d scenario excludes d1, d2, M_cd and replays cleanly onto master."""
    repo = abcd_repo["repo"]
    assert isinstance(repo, Path)

    out = io.StringIO()
    err = io.StringIO()
    rc = run(["-r", str(repo), "-m", "master", "-i", "*", "-e", "d"], stdout=out, stderr=err)

    assert rc == 0
    assert err.getvalue() == ""

    shas = out.getvalue().splitlines()
    expected_healthy = {
        abcd_repo["a1"],
        abcd_repo["a2"],
        abcd_repo["b1"],
        abcd_repo["b2"],
        abcd_repo["c1"],
        abcd_repo["c2"],
    }
    assert set(shas) == expected_healthy
    assert len(shas) == 6
    assert abcd_repo["d1"] not in shas
    assert abcd_repo["d2"] not in shas
    assert abcd_repo["m_cd"] not in shas

    # Parent commits must precede child commits for conflict-free cherry-picking
    assert shas.index(str(abcd_repo["a1"])) < shas.index(str(abcd_repo["a2"]))
    assert shas.index(str(abcd_repo["b1"])) < shas.index(str(abcd_repo["b2"]))
    assert shas.index(str(abcd_repo["c1"])) < shas.index(str(abcd_repo["c2"]))

    # Replay the exact output onto a fresh branch from master via real `git cherry-pick`
    _git(repo, "checkout", "-b", "clean-release", "master")
    _git(repo, "cherry-pick", *shas)

    assert (repo / "a.txt").read_text(encoding="utf-8") == "line 1\nline 2\n"
    assert (repo / "b.txt").read_text(encoding="utf-8") == "b step 1\nb step 2\n"
    assert (repo / "c.txt").read_text(encoding="utf-8") == "c step 1\nc step 2\n"
    assert not (repo / "dirty1.txt").exists()
    assert not (repo / "dirty2.txt").exists()


def test_purges_cherry_picked_dirty_commit_by_patch_id_unless_disabled(
    abcd_repo: dict[str, object],
) -> None:
    """Dirty commits cherry-picked onto a healthy branch are purged via patch-id by default."""
    repo = abcd_repo["repo"]
    assert isinstance(repo, Path)
    d1 = str(abcd_repo["d1"])

    _git(repo, "checkout", "-b", "e", "master")
    e1 = _commit_file(repo, "e.txt", "healthy e\n", "e1: healthy commit")
    _git(repo, "cherry-pick", d1)
    d1_cherry = _git(repo, "rev-parse", "HEAD")
    assert d1_cherry != d1

    # Default (SHA + patch-id): d1_cherry is purged using --purge alias
    out_default = io.StringIO()
    err_default = io.StringIO()
    rc1 = run(
        ["-r", str(repo), "-m", "master", "-i", "e", "--purge", "d"],
        stdout=out_default,
        stderr=err_default,
    )
    assert rc1 == 0
    assert out_default.getvalue().splitlines() == [e1]

    # With --no-patch-id: SHA-only keeps d1_cherry
    out_sha_only = io.StringIO()
    err_sha_only = io.StringIO()
    rc2 = run(
        ["-r", str(repo), "-m", "master", "-i", "e", "-p", "d", "--no-patch-id"],
        stdout=out_sha_only,
        stderr=err_sha_only,
    )
    assert rc2 == 0
    assert out_sha_only.getvalue().splitlines() == [e1, d1_cherry]


def test_file_include_and_file_purge_with_git_log_and_stdin(
    tmp_path: Path, abcd_repo: dict[str, object]
) -> None:
    """Supports full `git log` files, `--oneline` files, and `-` stdin while rejecting duplicate `-`."""
    repo = abcd_repo["repo"]
    assert isinstance(repo, Path)

    c_log = tmp_path / "c_commits.log"
    c_log.write_text(_git(repo, "log", "master..c"), encoding="utf-8")
    d_oneline = _git(repo, "log", "--oneline", "master..d")

    out = io.StringIO()
    err = io.StringIO()
    rc = run(
        ["-r", str(repo), "-m", "master", "-fi", str(c_log), "-fp", "-"],
        stdin=io.StringIO(d_oneline),
        stdout=out,
        stderr=err,
    )
    assert rc == 0
    assert err.getvalue() == ""
    assert out.getvalue().splitlines() == [str(abcd_repo["c1"]), str(abcd_repo["c2"])]

    # Claiming stdin ("-") more than once fails cleanly with exit code 2
    out_dup = io.StringIO()
    err_dup = io.StringIO()
    rc_dup = run(
        ["-r", str(repo), "-m", "master", "-fi", "-", "-fe", "-"],
        stdin=io.StringIO(""),
        stdout=out_dup,
        stderr=err_dup,
    )
    assert rc_dup == 2
    assert out_dup.getvalue() == ""
    assert "stdin" in err_dup.getvalue().lower() or "'-'" in err_dup.getvalue()


def test_cli_exit_codes_warnings_and_empty_output(
    tmp_path: Path, abcd_repo: dict[str, object]
) -> None:
    """Validates exit codes (0, 1, 2) and keeps stdout free of warnings/errors."""
    repo = abcd_repo["repo"]
    assert isinstance(repo, Path)

    # Missing both --include and --file-include -> exit code 2
    out_missing = io.StringIO()
    err_missing = io.StringIO()
    assert run(["-r", str(repo)], stdout=out_missing, stderr=err_missing) == 2
    assert out_missing.getvalue() == ""
    assert "--include" in err_missing.getvalue()

    # Unmatched glob emits warning to stderr, clean SHAs to stdout, exit code 0
    out_warn = io.StringIO()
    err_warn = io.StringIO()
    rc_warn = run(
        ["-r", str(repo), "-m", "master", "-i", "a", "-i", "nonexistent-*"],
        stdout=out_warn,
        stderr=err_warn,
    )
    assert rc_warn == 0
    assert out_warn.getvalue().splitlines() == [str(abcd_repo["a1"]), str(abcd_repo["a2"])]
    assert "nonexistent-*" in err_warn.getvalue()

    # Purging everything produces empty stdout and exit code 0 (safe for `xargs -r`)
    out_empty = io.StringIO()
    err_empty = io.StringIO()
    assert run(["-r", str(repo), "-m", "master", "-i", "d", "-e", "d"], stdout=out_empty, stderr=err_empty) == 0
    assert out_empty.getvalue() == ""

    # Runtime error (bad repo path) -> exit code 1, empty stdout
    out_err = io.StringIO()
    err_err = io.StringIO()
    assert run(["-r", str(tmp_path / "missing_repo"), "-i", "*"], stdout=out_err, stderr=err_err) == 1
    assert out_err.getvalue() == ""
    assert err_err.getvalue() != ""


def test_help_documents_git_log_and_cherry_pick_workflows() -> None:
    """`--help` clearly explains list-generation and `git cherry-pick` piping commands."""
    help_text = build_parser().format_help()
    assert "git log" in help_text
    assert "cherry-pick" in help_text
    assert "--file-include" in help_text
    assert "--exclude" in help_text
    assert "--purge" in help_text


def test_e2e_unrelated_empty_commits_and_broken_pipe_handling(
    abcd_repo: dict[str, object],
) -> None:
    """Unrelated `--allow-empty` commits survive purging, and BrokenPipeError exits cleanly."""
    repo = abcd_repo["repo"]
    assert isinstance(repo, Path)

    _git(repo, "checkout", "d")
    _git(repo, "commit", "--allow-empty", "-m", "dirty empty")
    d_empty = _git(repo, "rev-parse", "HEAD")

    _git(repo, "checkout", "-b", "empty-healthy", "master")
    _git(repo, "commit", "--allow-empty", "-m", "healthy empty")
    h_empty = _git(repo, "rev-parse", "HEAD")

    out = io.StringIO()
    err = io.StringIO()
    rc = run(["-r", str(repo), "-m", "master", "-i", "empty-healthy", "-e", "d"], stdout=out, stderr=err)
    assert rc == 0
    assert out.getvalue().splitlines() == [h_empty]
    assert d_empty not in out.getvalue()

    class _ClosedPipe(io.StringIO):
        def write(self, s: str) -> int:
            raise BrokenPipeError(32, "Broken pipe")

    err_pipe = io.StringIO()
    rc_pipe = run(["-r", str(repo), "-m", "master", "-i", "a"], stdout=_ClosedPipe(), stderr=err_pipe)
    assert rc_pipe == 0
    assert err_pipe.getvalue() == ""

