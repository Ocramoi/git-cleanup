# `cleanup` — User Guide (English)

> **Leia em Português:** [Guia do Usuário (`GUIA_DO_USUARIO.md`)](./GUIA_DO_USUARIO.md)

`cleanup` is a command-line tool and Python library that filters Git commits ahead of a base branch (such as `master` or `main`), removes commits originating from faulty/dirty branches or commit lists, and outputs a clean, deduplicated, topologically ordered sequence of commit SHAs ready to pipe directly into `git cherry-pick`.

---

## Table of Contents

1. [Overview & How It Works](#1-overview--how-it-works)
2. [Prerequisites & Installation](#2-prerequisites--installation)
3. [Quick Start](#3-quick-start)
4. [Command-Line Arguments Reference](#4-command-line-arguments-reference)
5. [Step-by-Step Workflows](#5-step-by-step-workflows)
6. [Integrating with Git & Other Tools](#6-integrating-with-git--other-tools)
7. [Programmatic Python API](#7-programmatic-python-api)
8. [Running Automated Tests & Building](#8-running-automated-tests--building)
9. [Troubleshooting & FAQ](#9-troubleshooting--faq)

---

## 1. Overview & How It Works

### 1.1 Before vs. After: Cleaning Multiple Contaminated Branches

In real-world integration workflows, an unhealthy branch **`d`** rarely stays isolated. Before anyone realizes `d` introduced a bug, its commits spread across neighboring work in four distinct ways:

- **Branch `d` (`d1 -> d2`) — Unhealthy / Dirty Branch:** Introduced a regression and must be completely purged (`-e "d"`).
- **Branch `a` (`a1 -> a2`) — Independent Healthy Branch:** Branched cleanly off `master`.
- **Branch `b` (`d1 -> b1 -> b2`) — Branched Off `d`:** Started from `d1`, inheriting dirty commit `d1` followed by healthy commits `b1` and `b2`.
- **Branch `c` (`c1 -> M_cd -> c2`) — Merged `d`:** Started cleanly from `master`, merged `d` via merge commit `M_cd` (pulling both `d1` and `d2` into `c`'s history), and continued with `c2`.
- **Branch `e` (`e1 -> d2'`) — Cherry-Picked / Rebased from `d`:** Branched from `master`, added `e1`, and cherry-picked `d2`—creating a **brand-new commit SHA `d2'`** that carries the exact same buggy diff.

#### Before: Contaminated Repository Graph

```mermaid
flowchart LR
    classDef base fill:#dbeafe,stroke:#2563eb,color:#1e3a8a
    classDef good fill:#dcfce7,stroke:#16a34a,color:#14532d
    classDef bad fill:#fee2e2,stroke:#dc2626,color:#7f1d1d
    classDef merge fill:#fef3c7,stroke:#d97706,color:#78350f

    m0["m0 (master)"]:::base
    d1["d1 (dirty - branch d)"]:::bad
    d2["d2 (dirty - branch d)"]:::bad
    a1["a1 (healthy - branch a)"]:::good
    a2["a2 (healthy - branch a)"]:::good
    b1["b1 (healthy - branch b)"]:::good
    b2["b2 (healthy - branch b)"]:::good
    c1["c1 (healthy - branch c)"]:::good
    M_cd["M_cd (merge d into c)"]:::merge
    c2["c2 (healthy - branch c)"]:::good
    e1["e1 (healthy - branch e)"]:::good
    d2p["d2' (cherry-pick of d2)"]:::bad

    m0 --> d1 --> d2
    m0 --> a1 --> a2
    d1 --> b1 --> b2
    m0 --> c1 --> M_cd --> c2
    d2 --> M_cd
    m0 --> e1 --> d2p
```

Plain-text view of the same graph:

```text
                a1 ─── a2                      (branch a: clean)
               ╱
              ╱        b1 ─── b2               (branch b: forked off dirty d1)
             ╱        ╱
    m0 (master) ─── d1 ─── d2                  (branch d: UNHEALTHY — purge!)
            │               ╲
            ├── c1 ──────── M_cd ─── c2        (branch c: merged dirty d)
            │
            └── e1 ─── d2'                     (branch e: cherry-picked d2 -> new SHA)
```

#### What Happens to Every Commit During `cleanup -m master -i "*" -e "d"`

| Commit(s) | Origin | Action | Reason |
| --- | --- | --- | --- |
| `m0` | `master` | **Ignored** | Already reachable from `--master` (`^master`) |
| `M_cd` | Merge commit on `c` | **Stripped** | `--no-merges` omits all merge nodes (prevents `cherry-pick` `-m` errors and stops `M_cd` from re-applying `d`'s diff) |
| `d1`, `d2` | Branch `d` (also in `b`, `c`) | **Purged** | Exact **SHA** match against excluded branch `d` |
| `d2'` | Cherry-pick on `e` | **Purged** | **`git patch-id --stable`** diff match against `d2` (caught even though `SHA(d2') != SHA(d2)`) |
| `a1, a2, b1, b2, c1, c2, e1` | Healthy work | **Kept** | Emitted in oldest-first topological order (`a1` before `a2`, `b1` before `b2`, `c1` before `c2`) |

#### After: Rebuilding `clean-release` via `git cherry-pick`

Running `git checkout -b clean-release master && cleanup -m master -i "*" -e "d" | xargs -r git cherry-pick` produces a clean, linear branch containing only the healthy work:

```mermaid
flowchart LR
    classDef base fill:#dbeafe,stroke:#2563eb,color:#1e3a8a
    classDef good fill:#dcfce7,stroke:#16a34a,color:#14532d

    m0["m0 (master)"]:::base --> a1["a1'"]:::good --> a2["a2'"]:::good --> b1["b1'"]:::good --> b2["b2'"]:::good --> c1["c1'"]:::good --> c2["c2'"]:::good --> e1["e1' (clean-release)"]:::good
```

```text
    m0 (master) ─── a1' ─── a2' ─── b1' ─── b2' ─── c1' ─── c2' ─── e1' (clean-release)
```

---

### 1.2 End-to-End Internal Execution Pipeline

Internally, `cleanup` is split into three focused layers: the CLI orchestrator (`src/cleanup/__init__.py`), the Git plumbing & log-file processor (`src/cleanup/processor/Git.py`), and the NumPy vectorized set processor (`src/cleanup/processor/Set.py`).

```mermaid
flowchart TD
    CLI["CLI Parser (__init__.py): validate flags & single stdin rule"]
    Repo["Git.__init__ & resolve_commit: verify repo & resolve --master SHA"]
    Sources["Input Resolution (Git.py)"]
    IncBranches["match_branches(--include) -> B_inc"]
    ExcBranches["match_branches(--exclude) -> B_exc"]
    IncFiles["parse_commit_file(--file-include) -> F_inc"]
    ExcFiles["parse_commit_file(--file-exclude) -> F_exc"]
    CollectInc["collect_included_commits: rev-list --no-merges --topo-order --reverse ^master"]
    CollectExc["collect_excluded_commits: rev-list --no-merges ^master"]
    PatchID["compute_patch_ids: stream git diff-tree -p | git patch-id --stable"]
    SetEngine["Set.process (Set.py): order-preserving dedup + NumPy ~np.isin masks"]
    Out["stdout: 40-char healthy SHAs (oldest-first) -> xargs -r git cherry-pick"]

    CLI --> Repo --> Sources
    Sources --> IncBranches & IncFiles --> CollectInc
    Sources --> ExcBranches & ExcFiles --> CollectExc
    CollectInc & CollectExc --> PatchID --> SetEngine --> Out
```

Key engineering details in this pipeline:
- **Sanitized Git environment:** Inherited `GIT_DIR` / `GIT_WORK_TREE` variables are stripped so `--repo` is never hijacked when running inside Git hooks or `git rebase -x`.
- **Constant-memory diff streaming:** `git diff-tree` pipes raw patches directly into `git patch-id --stable` over an OS pipe with concurrent `stdin`/`stderr` threads, so Python never buffers large diffs in RAM and never deadlocks on OS pipe buffers.
- **Zero wasted work:** When no excluded commits exist (or `--no-patch-id` is set), the `diff-tree | patch-id` pass is skipped completely.

---

### 1.3 Inside the NumPy Boolean Masking Engine (`Set.py`)

Standard `numpy.setdiff1d(base, exclude)` sorts SHA strings **alphabetically** (`00a1...` before `9f2c...`). Alphabetical sorting scrambles commit history: if child commit `a2` happens to start with `04...` while parent commit `a1` starts with `f8...`, `git cherry-pick` tries to apply `a2` before `a1` and fails with a conflict.

Instead, `Set.process()` keeps parallel 1D `np.str_` arrays in **exact topological order** and applies vectorized boolean masks:

```text
Step 1 — Deduplicated topological candidates & aligned patch-ids:
  candidates     = [  a1  ,   a2  ,   d1  ,   b1  ,   b2  ,   c1  ,   d2  ,   c2  ,   e1  ,  d2'  ]
  candidate_pids = [ P_a1 ,  P_a2 ,  P_d1 ,  P_b1 ,  P_b2 ,  P_c1 ,  P_d2 ,  P_c2 ,  P_e1 ,  P_d2 ]

Step 2 — Excluded SHAs & excluded patch-ids (from dirty branch d):
  excluded_shas  = [ d1, d2 ]
  excluded_pids  = [ P_d1, P_d2 ]

Step 3 — Vectorized boolean masks:
  sha_keep = ~np.isin(candidates, excluded_shas)
                 = [ True ,  True , False ,  True ,  True ,  True , False ,  True ,  True ,  True ]
                                      ▲                               ▲
                                 (purges d1)                     (purges d2)

  pid_keep = ~(has_pid & np.isin(candidate_pids, excluded_pids))
                 = [ True ,  True , False ,  True ,  True ,  True , False ,  True ,  True , False ]
                                                                                              ▲
                                                                                  (purges cherry-pick d2'!)

Step 4 — Combined mask (candidates[sha_keep & pid_keep]):
  result         = [  a1  ,   a2  ,   b1  ,   b2  ,   c1  ,   c2  ,   e1  ]   (exact parent -> child order!)
```

> **Empty-commit safeguard:** Commits created with `git commit --allow-empty` have no diff, so `git patch-id` emits nothing for them (stored as `""`). `has_pid = candidate_pids != ""` ensures two unrelated empty commits never match on `"" == ""`—empty commits are purged strictly by exact SHA.

---

### 1.4 Branch Exclusion (`--exclude`) vs. File Exclusion (`--file-exclude`)

`cleanup` intentionally distinguishes between purging an **entire branch** versus surgically purging **specific commits from a file**:

```text
Suppose branch feat/payments has:   m0 (master) ─── p1 (good) ─── p2 (bad!) ─── p3 (good)

Case A — Branch purge:  cleanup -m master -i "feat/*" -e "feat/payments"
  Purges the ENTIRE branch range master..feat/payments:
    ✗ p1   ✗ p2   ✗ p3   (0 commits kept from feat/payments)

Case B — File purge:    echo "<sha-of-p2>" > bad.txt
                        cleanup -m master -i "feat/*" -fe bad.txt
  Purges ONLY the listed commit(s), preserving healthy ancestors and descendants:
    ✓ p1   ✗ p2   ✓ p3   (emits: p1, p3)
```

---

### 1.5 Ordering Mixed Inputs (`--include` + `--file-include`)

When you pass a `git log` file (`--file-include`), two subtleties arise:
1. `git log` lists commits **newest-first** (`p3`, then `p2`), which is backwards for `git cherry-pick`.
2. If the file only listed `p3` (without `p1` or `p2`), walking `master..p3` naively would implicitly pull in `p1` and `p2` even though you never asked for them.

`cleanup` resolves both at once using a **Universe ∩ Allowed** mask:

```text
  Branch tips B_inc (e.g. feat/a: a1 -> a2)    File commits F_inc (newest-first: [p3, p2], omitting p1)
                     │                                                │
                     └──────────────────────┬─────────────────────────┘
                                            ▼
    Universe U = git rev-list --no-merges --topo-order --reverse ^master (B_inc + F_inc)
               = [ a1, a2, p1, p2, p3 ]     (oldest-first, merges & master commits stripped)
                                            │
    Allowed  A = C_branches ∪ F_inc         │
               = { a1, a2, p2, p3 }         (note: unlisted ancestor p1 is NOT in Allowed)
                                            ▼
    Ordered Candidates = U[np.isin(U, A)]
                       = [ a1, a2, p2, p3 ] (p2 reordered before p3, p1 kept out!)
```

---

## 2. Prerequisites & Installation

### Requirements
- **Python:** `>= 3.12`
- **Git:** `>= 2.20` available on `PATH`
- **Package manager:** [`uv`](https://docs.astral.sh/uv/)

### Setup (`uv` Virtual Environment)

From the `cleanup` project directory:

```bash
cd /path/to/CleanBranch/cleanup

# Create/update .venv and install dependencies
uv sync

# Verify CLI installation
uv run cleanup --help
```

### Running `cleanup` from Anywhere

You have three ways to run `cleanup` against any Git repository on your machine:

1. **Via `uv --directory` (no activation needed):**
   ```bash
   uv --directory /path/to/CleanBranch/cleanup run cleanup -r /path/to/target-repo -m master -i "*" -e "dirty-branch"
   ```
2. **Activating the virtual environment:**
   ```bash
   source /path/to/CleanBranch/cleanup/.venv/bin/activate
   cleanup -r /path/to/target-repo -m master -i "*" -e "dirty-branch"
   ```
3. **Installing globally for your user via `uv tool`:**
   ```bash
   uv tool install /path/to/CleanBranch/cleanup
   cleanup -r /path/to/target-repo -m master -i "*" -e "dirty-branch"
   ```

---

## 3. Quick Start

Create a fresh branch from `master` and cherry-pick all healthy commits across your branches while purging `feat/broken-auth`:

```bash
cd /path/to/target-repo

# 1. Preview the surviving commits (in exact cherry-pick order) before applying
cleanup -m master -i "feat/*" -i "fix/*" -e "feat/broken-auth" \
  | xargs -r git log --no-walk=unsorted --oneline

# 2. Create a new clean branch from master and apply them
git checkout -b release/clean master
cleanup -m master -i "feat/*" -i "fix/*" -e "feat/broken-auth" \
  | xargs -r git cherry-pick
```

> **Tip:** Always wrap glob patterns in quotes (e.g., `-i "feat/*"`, `-i "*"`) so your shell (`bash`/`zsh`) passes the pattern to `cleanup` instead of expanding `*` against files in your current directory.

---

## 4. Command-Line Arguments Reference

```text
usage: cleanup [-h] [--repo PATH] [--master BRANCH] [--include GLOB]
               [--file-include FILE] [--exclude GLOB] [--file-exclude FILE]
               [--remotes] [--no-patch-id]
```

### Options Summary

| Flag / Aliases | Default | Repeatable | Description |
| --- | --- | :---: | --- |
| `-r`, `--repo PATH` | `.` | No | Path to the target Git working tree or bare repository. |
| `-m`, `--master BRANCH` | `master` | No | Base branch, tag, remote ref (e.g. `origin/main`), or commit SHA. Only commits ahead of this ref are considered. |
| `-i`, `--include GLOB` | *(none)* | Yes | Shell-style glob pattern matching branches whose commits ahead of `--master` should be included. |
| `-fi`, `--file-include FILE` | *(none)* | Yes | File path (or `-` for `stdin`) containing commits to include. |
| `-e`, `--exclude`, `-p`, `--purge GLOB` | *(none)* | Yes | Shell-style glob pattern matching dirty branches whose commits ahead of `--master` must be purged. |
| `-fe`, `--file-exclude`, `-fp`, `--file-purge FILE` | *(none)* | Yes | File path (or `-` for `stdin`) containing specific dirty commits to purge. |
| `-R`, `--remotes` | `False` | No | Also match unprefixed `--include`/`--exclude` globs against remote-tracking branches (`refs/remotes/*`). |
| `--no-patch-id` | `False` | No | Disable `git patch-id` diff matching and purge strictly by exact commit SHA. |
| `-h`, `--help` | — | No | Show CLI documentation and copy-pasteable Git examples, then exit. |

### Important Rules & Semantics

- **At least one inclusion source is required:** You must supply `--include` (`-i`) and/or `--file-include` (`-fi`). Omitting both exits with code `2` so `cleanup` never dumps an entire repository by accident.
- **Exclusions are optional:** If you omit `--exclude` and `--file-exclude`, `cleanup` simply outputs all deduplicated, non-merge candidate commits ahead of `--master` in oldest-first topological order.
- **`--exclude` (branch) vs. `--file-exclude` (file):**
  - `--exclude "feat/bad"` purges **every** commit on `feat/bad` ahead of `--master`.
  - `--file-exclude bad_commits.txt` purges **only the specific commits listed in the file** (leaving any earlier healthy ancestor commits intact).
- **Local vs. Remote branch matching:**
  - By default, unprefixed patterns like `-i "feat/*"` match local branches (`refs/heads/*`).
  - Patterns explicitly starting with a remote name (e.g., `-i "origin/feat/*"`) or `refs/remotes/` match remote-tracking branches automatically, even without `--remotes`.
  - Passing `--remotes` (`-R`) makes unprefixed patterns like `-i "feat/*"` or `-i "*"` match both local branches and remote-tracking branches (`refs/remotes/*`), automatically skipping symbolic refs like `origin/HEAD`.
- **Single `stdin` (`-`) rule:** At most one `-fi -` or `-fe -` flag may read from `stdin` in a single invocation.

### Exit Codes

| Exit Code | Meaning | `stdout` | `stderr` |
| :---: | --- | --- | --- |
| `0` | Success (including when 0 healthy commits remain) | Surviving 40-char SHAs (or empty) | Optional warnings (e.g., unmatched branch globs) |
| `1` | Runtime error (invalid repo, unknown `--master`, missing file, unknown SHA) | Empty | Error description (`error: ...`) |
| `2` | Invalid CLI usage (missing inclusion flags, duplicate `-` stdin, unknown flag) | Empty | `argparse` usage error |

---

## 5. Step-by-Step Workflows

### Workflow 1: Branch Pattern Filtering

Include multiple branch families and purge multiple faulty branches in one pass:

```bash
cleanup -r /path/to/repo -m main \
  -i "feat/*" \
  -i "fix/*" \
  -i "chore/*" \
  -e "feat/experimental-*" \
  -p "fix/broken-migration"
```

### Workflow 2: Using `git log` Commit List Files

`--file-include` (`-fi`) and `--file-exclude` (`-fe` / `-fp`) automatically parse **all common `git log` formats** (plus UTF-8 BOMs, ANSI colors, `#` comments, short 7+ char SHAs, and mixed files):

1. **Standard `git log` output** (merge commits and message bodies are ignored safely):
   ```bash
   git -C /path/to/repo log master..feat/payments > include.log
   ```
2. **One-line / graph `git log` output:**
   ```bash
   git -C /path/to/repo log --oneline --graph --decorate master..feat/buggy > purge.log
   ```
3. **Raw SHA lists (`git log --format=%H` or `git rev-list`):**
   ```bash
   git -C /path/to/repo log --no-merges --format=%H master..feat/reporting >> include.log
   ```
4. **Hand-curated SHA files with comments:**
   ```text
   # Hotfix commits to include
   a1b2c3d4
   9f8e7d6c
   ```

Run `cleanup` with those files (even if `git log` wrote them newest-first, `cleanup` automatically reorders them oldest-first topologically!):

```bash
cleanup -r /path/to/repo -m master -fi include.log -fe purge.log
```

### Workflow 3: Filtering Remote Branches After `git fetch`

When working on a CI runner or freshly fetched repo where branches haven't been checked out locally:

```bash
git -C /path/to/repo fetch --all --prune

cleanup -r /path/to/repo \
  -m origin/main \
  --remotes \
  -i "feat/*" \
  -e "feat/revert-me-*"
```

### Workflow 4: Combining Branch Globs + `stdin` (`-`)

Pipe a targeted `git log` list directly into `cleanup` while also matching branch globs:

```bash
# Purge the last 2 commits of feat/partially-bad while keeping the rest of feat/*
git -C /path/to/repo log -n 2 --format=%H feat/partially-bad \
  | cleanup -r /path/to/repo -m master -i "feat/*" -fp -
```

---

## 6. Integrating with Git & Other Tools

### Piping into `git cherry-pick`

- **Linux / GNU `xargs` (`-r` skips running if output is empty):**
  ```bash
  git checkout -b clean-integration master
  cleanup -m master -i "*" -e "dirty-branch" | xargs -r git cherry-pick
  ```
- **macOS / BSD / Portable POSIX shell (works everywhere without `xargs -r`):**
  ```bash
  git checkout -b clean-integration master
  commits=$(cleanup -m master -i "*" -e "dirty-branch")
  [ -n "$commits" ] && git cherry-pick $commits
  ```
- **Two-step review-then-apply via file (recommended for large integrations):**
  ```bash
  # Step 1: Save clean commit list
  cleanup -m master -i "*" -e "dirty-branch" > clean-commits.txt

  # Step 2: Inspect human-readable commit titles in exact apply order
  xargs -r git log --no-walk=unsorted --oneline < clean-commits.txt

  # Step 3: Apply onto new branch
  git checkout -b clean-integration master
  xargs -r git cherry-pick < clean-commits.txt
  ```

### Inspecting Commits Before Applying (`git log` / `git show`)

```bash
# View one-line summaries in exact oldest-first apply order
cleanup -m master -i "feat/*" -e "feat/bad" \
  | xargs -r git log --no-walk=unsorted --oneline --decorate

# Inspect changed files (--stat) for every surviving commit
cleanup -m master -i "feat/*" -e "feat/bad" \
  | xargs -r git show --stat --oneline --no-patch
```

### Interactive Selection with `fzf`

Let a developer interactively pick which branches to purge with `fzf -m`, then preview the surviving commits:

```bash
exclude_args=()
while IFS= read -r br; do
  [ -n "$br" ] && exclude_args+=(-e "$br")
done < <(git for-each-ref --format='%(refname:short)' refs/heads | fzf -m --prompt="Select dirty branches to purge > ")

cleanup -m master -i "*" "${exclude_args[@]}" \
  | xargs -r git log --no-walk=unsorted --oneline
```

### CI / Automated Conflict Dry-Run

In CI pipelines, verify whether all healthy commits cherry-pick cleanly onto `origin/main` inside a temporary detached worktree without touching your working branch:

```bash
tmp_wt=$(mktemp -d)
git worktree add --detach "$tmp_wt" origin/main
trap 'git worktree remove --force "$tmp_wt"' EXIT

if cleanup -m origin/main --remotes -i "feat/*" -e "feat/broken" \
    | xargs -r git -C "$tmp_wt" cherry-pick; then
  echo "All healthy commits apply cleanly!"
else
  echo "Conflict detected during cherry-pick." >&2
  git -C "$tmp_wt" status --short >&2
  exit 1
fi
```

---

## 7. Programmatic Python API

In addition to the CLI, `cleanup` can be imported directly in Python automation scripts with full static type annotations:

### Calling the CLI Runner in Memory (`cleanup.run`)

```python
import io
from cleanup import run

stdout_buf = io.StringIO()
stderr_buf = io.StringIO()

exit_code = run(
    ["-r", "/path/to/repo", "-m", "master", "-i", "feat/*", "-e", "feat/dirty"],
    stdout=stdout_buf,
    stderr=stderr_buf,
)

if exit_code == 0:
    clean_shas: list[str] = stdout_buf.getvalue().splitlines()
```

### Using `Git` and `Set` Processors Directly

```python
import numpy as np
from cleanup.processor import Git, Set

git = Git("/path/to/repo")
master_sha = git.resolve_commit("master")

inc_refs, _ = git.match_branches(["feat/*"])
exc_refs, _ = git.match_branches(["feat/dirty"])

included = git.collect_included_commits(master_sha, inc_refs, file_commits=[])
excluded = git.collect_excluded_commits(master_sha, exc_refs, file_commits=[])

patch_map = git.compute_patch_ids(np.concatenate([included, excluded]))
healthy_shas = Set(
    base=included,
    exclude=excluded,
    base_patch_ids=[patch_map.get(s, "") for s in included.tolist()],
    exclude_patch_ids=[patch_map.get(s, "") for s in excluded.tolist()],
).process()

print(healthy_shas.tolist())
```

---

## 8. Running Automated Tests & Building

`cleanup` includes an automated `pytest` test suite covering NumPy set operations, Git plumbing, file parsing edge cases, and real `git cherry-pick` branch reconstruction.

```bash
cd /path/to/CleanBranch/cleanup

# Run the entire test suite with verbose output
uv run pytest -v

# Run a specific test module
uv run pytest tests/test_set.py -v    # NumPy Set processor unit tests
uv run pytest tests/test_git.py -v    # Git plumbing & log-file parser integration tests
uv run pytest tests/test_cli.py -v    # End-to-end CLI & real git cherry-pick tests

# Run tests matching a keyword
uv run pytest -k "patch_id" -v

# Build source distribution (.tar.gz) and wheel (.whl)
uv build
```

---

## 9. Troubleshooting & FAQ

### `warning: --include pattern 'feat/*' matched no branches.`
- **Unchecked-out remote branches:** By default, unprefixed globs only search local branches (`refs/heads/*`). Pass `--remotes` (`-R`) or prefix with the remote name (`-i "origin/feat/*"`).
- **Shell glob expansion:** Always quote globs (`-i "feat/*"`) so your shell doesn't expand `*` into local filenames before invoking `cleanup`.

### `error: Unknown revision or branch 'master'`
- Your repository probably uses `main` or `develop` (or only has `origin/master` fetched). Pass `-m main` or `-m origin/master`.

### `cleanup` exited with `0` and printed nothing
- Either all matching commits are already reachable from `--master`, or every candidate commit was eliminated by your `--exclude` / `--file-exclude` filters. Exit code `0` with empty `stdout` is intentional so `xargs -r git cherry-pick` safely performs a no-op.

### `git cherry-pick` stops with a merge conflict
- This happens when a healthy commit (for example, `b1` on branch `b`) modified the exact same lines created or edited by a purged commit (`d1` on dirty branch `d`).
- Resolve the conflict normally in Git:
  1. Inspect conflicted files with `git status`.
  2. Edit the file(s) to keep only the desired healthy state.
  3. Run `git add <files>` and `git cherry-pick --continue` (or `git cherry-pick --abort` to cancel).

### Why was a commit on my healthy branch purged even though its SHA wasn't on the dirty branch?
- By default, `cleanup` matches purged commits by **both SHA and `git patch-id --stable`**. If someone cherry-picked or rebased a commit from the dirty branch onto a healthy branch (or if an identical patch was made independently), `cleanup` detects the identical diff and purges it. Pass `--no-patch-id` if you want strict SHA-only filtering.
