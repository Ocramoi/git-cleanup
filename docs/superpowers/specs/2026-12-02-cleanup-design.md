# `cleanup` — Git Healthy Commit Filter Design Specification

- **Date:** 2026-12-02
- **Package:** `cleanup` (`/home/ocramoi/WeMov/CleanBranch/cleanup`)
- **Entry Point:** `cleanup = "cleanup:main"` (`src/cleanup/__init__.py`)

---

## 1. Intent and Why

When an integration workflow accumulates multiple unmerged branches ahead of a base branch (`master`)—including branches forked from other feature branches (`b` created from `d`) or branches that merged other feature branches (`c` merged with `d`)—a faulty branch (`d`) contaminates downstream branches. Manually untangling which commits are safe to replay onto a fresh branch is error-prone.

`cleanup` solves this by computing the exact, deduplicated, topologically ordered sequence of healthy non-merge commits ahead of a base branch (`master`), removing any commits originating from dirty branches or dirty commit lists (matched by both commit SHA and `git patch-id`), and printing the surviving hashes to `stdout` ready to pipe directly into `git cherry-pick`.

---

## 2. Goals, Non-Goals, and Anti-Goals

### Goals
1. **Flexible inclusion sources:** Collect candidate commits ahead of a base branch (`--master`) from repeatable branch glob patterns (`--include` / `-i`) and/or commit list files (`--file-include` / `-fi`).
2. **Flexible purge/exclusion sources:** Collect commits to purge from repeatable branch glob patterns (`--exclude` / `-e` / `--purge` / `-p`) and/or commit list files (`--file-exclude` / `-fe` / `--file-purge` / `-fp`).
3. **Merge-commit omission:** Strip all merge commits (`--no-merges`) so merge nodes (such as `c <- d`) never cause `git cherry-pick` to fail or re-introduce dirty diffs.
4. **Zero-effort `SHA + patch-id` purging:** Automatically purge excluded commits both by full commit SHA and by `git patch-id --stable` diff identity inside `cleanup`, requiring no extra steps or special file formats from the user.
5. **Cherry-pick-safe ordering:** Preserve strict oldest-first topological order (`git rev-list --topo-order --reverse`) across all surviving commits using NumPy order-preserving boolean masking.
6. **Pipe-ready CLI UX:** Emit only clean 40-character commit SHAs (one per line) on `stdout`, send diagnostics/errors exclusively to `stderr`, and include copy-pasteable `git log` and `git cherry-pick` recipes in `cleanup --help`.
7. **Code quality:** Explicit Python type annotations throughout, thorough docstrings on modules/classes/methods, and comprehensive automated tests run via `uv`.

### Non-Goals
- Mutating the Git repository (creating branches, running `git cherry-pick`, or resolving cherry-pick conflicts). `cleanup` is strictly read-only and composes with standard `git` CLI commands.
- Rewriting diffs inside healthy commits that have textual line dependencies on purged commits (standard `git cherry-pick` conflict resolution handles any textual overlap when replaying).

### Anti-Goals
- Sorting commit SHAs lexicographically (e.g., raw `np.setdiff1d` output), which destroys topological parent-before-child ordering and breaks `git cherry-pick`.
- Emitting merge commits or non-SHA text to `stdout`.
- Forcing users to manually run `git patch-id` or pass rigid formatting flags when generating commit list files.

---

## 3. Constraints

- **Runtime & Packaging:** Python `>=3.12` (workspace `.python-version` is `3.14.10`), managed with `uv` and built with `uv_build`.
- **Dependencies:** Only `numpy>=2.5.5` plus the Python standard library and the system `git` binary.
- **Entry Point:** Must expose `main() -> None` in `src/cleanup/__init__.py` mapped to `[project.scripts] cleanup = "cleanup:main"`.
- **Typing & Documentation:** Full static type annotations (`numpy.typing.NDArray[np.str_]`, `Path`, `Sequence`, etc.) and clear docstrings across all modules.

---

## 4. Approaches Considered

### Approach 1: Batched Git Plumbing + NumPy Order-Preserving Set Engine *(Selected)*
- **Summary:** Keep a clean three-part architecture (`__init__.py` CLI, `Git` plumbing/file-parsing layer, `Set` NumPy array engine). `Git` resolves branch globs, runs batched `git rev-list --topo-order --reverse --no-merges` and streamed `git diff-tree | git patch-id --stable` commands, and normalizes commit list files. `Set` performs order-preserving deduplication and vectorized boolean masking (`~np.isin`) across both commit SHAs and patch IDs.
- **Trade-offs:** Requires a valid `--repo` (default `.`) even when operating from commit files, in exchange for guaranteed merge stripping, cross-source topological ordering, and automatic `patch-id` calculation on every run.
- **Why chosen:** Gives identical correctness guarantees across branch patterns, `git log` files, and mixed invocations while leveraging NumPy vectorized operations cleanly.

### Approach 2: Hybrid Offline File Mode + Git Mode *(Rejected)*
- **Summary:** Treat file-only runs as pure text subtraction without touching `git`, only invoking `git` when branch globs are given.
- **Trade-offs:** Works outside a repository for flat SHA files, but loses automatic `patch-id` matching, merge filtering, and topological sorting whenever branch globs are omitted.

### Approach 3: Pure `git rev-list --cherry-pick` Without a Separate Set Layer *(Rejected)*
- **Summary:** Push all filtering into symmetric `git rev-list --cherry-pick --right-only A...B` expressions and drop the NumPy set processor.
- **Trade-offs:** Less Python code, but `A...B` symmetric revision syntax cannot directly combine arbitrary `--file-include` / `--file-exclude` commit subsets with branch globs, and discards the project's NumPy set design.

---

## 5. Confirmed Decisions vs. Designer Calls

### Confirmed by Partner
1. **Architecture:** Approach 1 (Batched Git Plumbing + NumPy Order-Preserving Set Engine).
2. **Merge commits:** Omit merge commits (`--no-merges`) when generating commit history so merges never pollute cherry-pick lists.
3. **Purging strategy:** Filter excluded commits by **both commit SHA and `git patch-id --stable`** automatically inside `cleanup`.
4. **CLI `--help` integration docs:** Document how to generate commit list files with `git log` and how to pipe `cleanup` output into `git cherry-pick` directly in `--help`.

### Designer Calls (Settled for Coherence)
1. **Consolidated, repeatable CLI flags:**
   - `--repo` / `-r` (default `"."`): Path to target Git repository.
   - `--master` / `-m` (default `"master"`): Base branch or commit-ish.
   - `--include` / `-i` (`action="append"`): Repeatable glob pattern(s) for branches to include.
   - `--file-include` / `-fi` (`action="append"`): Repeatable path(s) to commit list files to include (`"-"` reads `stdin`).
   - `--exclude` / `-e` / `--purge` / `-p` (`action="append"`, `dest="exclude"`): Consolidated aliases for repeatable dirty branch glob pattern(s) to purge.
   - `--file-exclude` / `-fe` / `--file-purge` / `-fp` (`action="append"`, `dest="file_exclude"`): Consolidated aliases for repeatable dirty commit list file(s) to purge (`"-"` reads `stdin`; at most one flag may claim `"-"`).
   - `--remotes` / `-R` (`action="store_true"`): Also match remote-tracking branches (`refs/remotes/*`, skipping `*/HEAD`) in addition to local branches (`refs/heads/*`). Patterns that explicitly begin with `<remote>/` or `refs/remotes/` match remote-tracking branches automatically even without `--remotes`.
   - `--no-patch-id` (`action="store_true"`): Optional escape hatch to filter strictly by SHA without computing `git patch-id`.
2. **Required inputs & unmatched patterns:**
   - At least one of `--include` or `--file-include` must be supplied (otherwise exit `2` with usage error, avoiding accidental dumps of an entire repo).
   - Exclusion flags (`--exclude`, `--file-exclude`) are optional; if omitted or empty, all deduplicated non-merge candidate commits ahead of `--master` are emitted in topological order.
   - If a supplied `--include` or `--exclude` pattern matches zero branches, emit a clear warning to `stderr` (do not silently ignore typos, and do not pollute `stdout`).
3. **Flexible `git log` file parser:**
   - Supports three input formats seamlessly without flags:
     1. Standard `git log` output (`commit <7..40-hex>` header lines, ignoring indented commit messages so hex-like English words in bodies are never misread as SHAs).
     2. `git log --oneline` (with or without `--graph` / `--decorate`, extracting the leading `<7..40-hex>` hash per line).
     3. Raw commit lists (`git rev-list` or `git log --format=%H`, ignoring blank lines and `#` comments).
   - Resolves short/full hashes in batch via `git cat-file --batch-check` (supporting commit and tag objects peeled via `^{commit}` fallback with `git rev-parse`), raising a clear error on unknown revisions.
4. **Canonical topological ordering across branches + files:**
   - Branch inclusions `B_inc` expand to `C_branches = git rev-list --no-merges ^<master> --stdin` (passing `B_inc`).
   - File inclusions `F_inc` represent specific commits (not implicitly pulling in unrequested ancestors).
   - To order `C_branches ∪ F_inc` topologically while stripping merges and commits already in `<master>`, compute `U = git rev-list --topo-order --reverse --no-merges ^<master> --stdin` over `B_inc + F_inc`, then mask `U` with `np.isin(U, union(C_branches, F_inc))`.
   - Branch exclusions `B_exc` expand to `E_branches = git rev-list --no-merges ^<master> --stdin` (passing `B_exc`). File exclusions `F_exc` are resolved to full commit SHAs (merge commits in `F_exc` are harmlessly ignored since candidates are already merge-free; commits in `F_exc` ahead of `master` have their SHAs and patch IDs added to the purge sets).
5. **Empty-commit safety in `patch-id`:**
   - Stream `git diff-tree -p --root --no-ext-diff --no-textconv --stdin` directly into `git patch-id --stable` via OS pipe (constant Python memory).
   - Empty commits (`--allow-empty`) produce no diff and thus no `patch-id`. They are matched by SHA only; missing `patch-id` entries are never matched against each other.
6. **Exit codes & `stdout`/`stderr` contract:**
   - `stdout`: Strictly 40-char commit SHAs, one per line, oldest-first. Empty output (0 bytes) if no healthy commits remain (compatible with `xargs -r git cherry-pick`).
   - `stderr`: Warnings and error messages only.
   - Exit codes: `0` on success, `2` on CLI argument errors, `1` on repository/file/git execution errors.

---

## 6. Architecture & Data Flow

```text
CLI Args (__init__.py)
   │
   ▼
Git Processor (processor/Git.py)
   ├─ Validate repo & resolve --master commit
   ├─ Match branch globs -> B_inc, B_exc
   ├─ Parse commit files -> F_inc, F_exc (resolve short SHAs)
   ├─ Ordered candidates: U = rev-list --topo-order --reverse --no-merges ^master (B_inc + F_inc)
   │                      candidates = mask U to (C_branches ∪ F_inc)
   ├─ Excluded commits:   excluded   = E_branches ∪ F_exc (filtered to non-ancestors of master)
   └─ Patch IDs (if enabled): stream diff-tree | patch-id --stable for (candidates ∪ excluded)
   │
   ▼
Set Processor (processor/Set.py)
   ├─ Order-preserving deduplication on candidates (np.unique(..., return_index=True))
   ├─ SHA mask:      ~np.isin(candidate_shas, excluded_shas)
   └─ Patch-ID mask: ~(has_patch_id & np.isin(candidate_pids, excluded_pids))
   │
   ▼
stdout: surviving SHAs (oldest-first, one per line)
```

### Reference Example Verification (`a`, `b`, `c`, `d` over `master`)
- `master`: `m0`
- `d` (dirty): `m0 -> d1 -> d2`
- `a` (healthy from `master`): `m0 -> a1 -> a2`
- `b` (branched from `d`): `m0 -> d1 -> b1`
- `c` (from `master`, merged `d`, plus `c2`): `m0 -> c1 -> M_cd(c1, d2) -> c2`
- **Invocation:** `cleanup -r /path/to/repo -m master -i a -i b -i c -e d` (or `-i "*" -e d`)
- **Candidates (`^master a b c --no-merges --topo-order --reverse`):** `[a1, a2, d1, b1, c1, d2, c2]` (`M_cd` stripped by `--no-merges`)
- **Excluded (`^master d --no-merges`):** `[d1, d2]` (plus their `patch-id`s, catching any cherry-picked copy `d1'` too)
- **Surviving output:** `a1`, `a2`, `b1`, `c1`, `c2` in topological parent-before-child order, ready for `git checkout -b clean master && cleanup ... | xargs -r git cherry-pick`.

---

## 7. Left to the Builder

- Exact internal method breakdown and helper dataclasses/exceptions inside `src/cleanup/processor/Git.py`, `src/cleanup/processor/Set.py`, and `src/cleanup/__init__.py` (retaining clean imports and full type annotations).
- Exact wording and formatting of `--help` examples and `README.md` usage guide, provided they cover:
  1. Branch-pattern workflow (`-i` / `-e`),
  2. Generating commit files with `git log` (`--file-include` / `--file-exclude`),
  3. Piping `cleanup` output into `git cherry-pick` on a newly created branch (`xargs -r git cherry-pick`).
- Dev test suite structure under `tests/` (`pytest` via `uv add --dev pytest` or `unittest`) covering the `a/b/c/d` branch graph, cherry-picked dirty commits (`patch-id`), empty commits, `git log` file formats, CLI argument handling, and topological ordering.
