# `cleanup` Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans with superpowers:test-driven-development to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build the `cleanup` CLI tool that computes a deduplicated, oldest-first, merge-free list of healthy Git commits ahead of a base branch (`master`), purging dirty commits by both SHA and `git patch-id` so the output pipes cleanly into `git cherry-pick`.

**Architecture:** Three focused modules under `src/cleanup/`: `processor/Set.py` (order-preserving NumPy set filtering over SHAs and patch IDs), `processor/Git.py` (batched `git` plumbing for branch globs, flexible `git log` file parsing, topological ordering, and streamed `patch-id` extraction), and `__init__.py` (`argparse` CLI with `git` recipes, strict `stdout`/`stderr` separation, and exit-code handling).

**Tech Stack:** Python `>=3.12` (`3.14.10` venv), `numpy>=2.5.5`, `pytest>=9.2.0`, `uv`, Git CLI (`subprocess`).

**Spec:** `/home/ocramoi/WeMov/CleanBranch/cleanup/docs/superpowers/specs/2026-12-02-cleanup-design.md`

## Global Constraints

- Entry point MUST remain `cleanup = "cleanup:main"` in `src/cleanup/__init__.py`.
- Explicit static type annotations (`NDArray[np.str_]`, `Path`, `Sequence`, etc.) and clear docstrings on all public modules, classes, and functions.
- `stdout` emits strictly 40-char commit SHAs (one per line, oldest-first); all warnings and errors go to `stderr`.
- Merge commits are always omitted (`--no-merges`).
- Purging matches both commit SHA and `git patch-id --stable` by default (with `--no-patch-id` opt-out).

## Review Focus

1. **Hex-like words in full `git log` message bodies** (`facade1`, `defaced`, `deadbeef` on indented body lines) must be ignored rather than misparsed as commit hashes.
2. **Claiming `stdin` (`"-"`) more than once** across `--file-include` / `--file-exclude` must fail cleanly with exit code `2` instead of silently reading an exhausted stream.
3. **Unrelated empty commits (`--allow-empty`)** on healthy vs. dirty branches have no `patch-id` and must never collide—only identical SHAs purge empty commits.
4. **Same-second commits listed newest-first in `--file-include`** must still be emitted parent-before-child via `--topo-order --reverse`.
5. **Remote symbolic refs (`origin/HEAD`)** must be skipped when matching `--remotes` branch globs.

---

### Task 1: Order-Preserving NumPy `Set` Processor

**Files:**
- Modify: `src/cleanup/processor/Set.py`
- Test: `tests/test_set.py`

**Interfaces:**
- Produces:
  - `class Set` in `cleanup.processor.Set`:
    - `__init__(self, base: NDArray[np.str_] | Sequence[str], exclude: NDArray[np.str_] | Sequence[str], base_patch_ids: NDArray[np.str_] | Sequence[str] | None = None, exclude_patch_ids: NDArray[np.str_] | Sequence[str] | None = None) -> None`
    - `deduplicate_preserving_order(values: NDArray[np.str_]) -> NDArray[np.str_]` (static method)
    - `process(self) -> NDArray[np.str_]` — returns 1D `np.str_` array of surviving `base` SHAs in exact original first-seen order, removing entries matching `exclude` by SHA or non-empty `patch-id`.

- [ ] **Step 1: Write failing tests in `tests/test_set.py`** covering order preservation (anti-`setdiff1d` alphabetical sort), first-seen deduplication, SHA exclusion, `patch-id` exclusion, empty `patch-id` non-collision, empty inputs, and misaligned `base_patch_ids` length validation.
- [ ] **Step 2: Run `uv run pytest tests/test_set.py -v` and confirm RED.**
- [ ] **Step 3: Implement `Set` in `src/cleanup/processor/Set.py` with full types and docstrings.**
- [ ] **Step 4: Run `uv run pytest tests/test_set.py -v` and confirm GREEN.**

---

### Task 2: Batched Git Plumbing & Log-File Processor

**Files:**
- Modify: `src/cleanup/processor/Git.py`
- Modify: `src/cleanup/processor/__init__.py`
- Test: `tests/test_git.py`

**Interfaces:**
- Produces:
  - `CleanupError(Exception)` in `cleanup.processor.Git`
  - `class Git` in `cleanup.processor.Git`:
    - `__init__(self, repo_path: str | Path = ".") -> None` (validates Git worktree/bare repo)
    - `resolve_commit(self, rev: str) -> str`
    - `match_branches(self, patterns: Sequence[str], *, include_remotes: bool = False, ignore_branch: str | None = None) -> tuple[list[str], list[str]]` — returns `(matched_ref_names, unmatched_patterns)`
    - `parse_commit_file(self, path: str | Path, stdin_text: str | None = None) -> list[str]` — parses `git log`, `git log --oneline`, or raw SHAs and batch-resolves to 40-char commit SHAs
    - `collect_included_commits(self, master: str, branches: Sequence[str], file_commits: Sequence[str]) -> NDArray[np.str_]` — oldest-first `--topo-order --reverse --no-merges` ahead of `master`
    - `collect_excluded_commits(self, master: str, branches: Sequence[str], file_commits: Sequence[str]) -> NDArray[np.str_]` — unique non-merge commits ahead of `master` to purge
    - `compute_patch_ids(self, commits: Sequence[str] | NDArray[np.str_]) -> dict[str, str]` — streams `git diff-tree -p --root --no-ext-diff --no-textconv --stdin | git patch-id --stable`

- [ ] **Step 1: Write failing integration tests in `tests/test_git.py`** using temporary Git repos (`tmp_path`) covering repo/master validation, local & remote branch matching (skipping `origin/HEAD`), `git log` / `--oneline` / raw file parsing (including hex-like body words), same-second topological ordering, unrequested ancestor exclusion for file commits, and streamed `patch-id` mapping (including cherry-picks and `--allow-empty`).
- [ ] **Step 2: Run `uv run pytest tests/test_git.py -v` and confirm RED.**
- [ ] **Step 3: Implement `Git` and `CleanupError` in `src/cleanup/processor/Git.py` and re-export in `src/cleanup/processor/__init__.py`.**
- [ ] **Step 4: Run `uv run pytest -v` and confirm GREEN.**

---

### Task 3: CLI Entry Point, End-to-End Cherry-Pick Tests, and Docs

**Files:**
- Modify: `src/cleanup/__init__.py`
- Modify: `pyproject.toml`
- Modify: `README.md`
- Test: `tests/test_cli.py`

**Interfaces:**
- Consumes: `Git`, `CleanupError`, `Set` from `cleanup.processor`
- Produces:
  - `build_parser() -> argparse.ArgumentParser`
  - `run(argv: Sequence[str] | None = None, *, stdin: TextIO | None = None, stdout: TextIO | None = None, stderr: TextIO | None = None) -> int`
  - `main() -> None` (calls `sys.exit(run())`)

- [ ] **Step 1: Write failing end-to-end tests in `tests/test_cli.py`** covering the `a/b/c/d` branch graph piped into real `git cherry-pick` on a fresh branch, cherry-picked dirty commit purged by default and kept with `--no-patch-id`, `--purge`/`--file-purge` aliases, `git log` file workflows, duplicate `"-"` stdin error, unmatched-glob `stderr` warning without polluting `stdout`, exit codes (`0`, `1`, `2`), and `--help` recipes.
- [ ] **Step 2: Run `uv run pytest tests/test_cli.py -v` and confirm RED.**
- [ ] **Step 3: Implement `src/cleanup/__init__.py`, update `pyproject.toml` metadata, and write `README.md`.**
- [ ] **Step 4: Run `uv run pytest -v` and `uv run cleanup --help` and confirm GREEN.**
