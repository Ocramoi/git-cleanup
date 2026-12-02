# `cleanup`

> **Documentation / Documentação:** [User Guide (English)](./docs/USER_GUIDE.md) | [Guia do Usuário (Português)](./docs/GUIA_DO_USUARIO.md)

Filter a set of Git branches and/or `git log` commit lists against a base branch (`master`), purging commits originating from faulty branches or exclusion lists so you can replay only healthy commits onto a fresh branch with `git cherry-pick`.

## How It Works at a Glance

```text
BEFORE (contaminated branches ahead of master):

                a1 ─── a2                      (branch a: clean)
               ╱
              ╱        b1 ─── b2               (branch b: forked off dirty d1)
             ╱        ╱
    m0 (master) ─── d1 ─── d2                  (branch d: UNHEALTHY — purge with -e "d")
            │               ╲
            ├── c1 ──────── M_cd ─── c2        (branch c: merged dirty d)
            │
            └── e1 ─── d2'                     (branch e: cherry-picked d2 -> new SHA)

AFTER (git checkout -b clean-release master && cleanup -m master -i "*" -e "d" | xargs -r git cherry-pick):

    m0 (master) ─── a1' ─── a2' ─── b1' ─── b2' ─── c1' ─── c2' ─── e1' (clean-release)
     (M_cd omitted by --no-merges | d1, d2 purged by SHA | d2' purged by git patch-id)
```

## Features

- **Topological, cherry-pick-ready ordering:** Preserves oldest-first parent-before-child order (`git rev-list --topo-order --reverse`) via NumPy boolean masking instead of sorting commit hashes alphabetically.
- **Automatic merge-commit stripping (`--no-merges`):** Omits merge commits so `git cherry-pick` never fails on `-m` or re-introduces dirty work merged into healthy branches (e.g., `c` merged with dirty branch `d`).
- **Zero-effort `SHA + git patch-id` purging:** Removes dirty commits whether they were inherited by branching (`b` forked from `d`), merged (`c` merged `d`), or cherry-picked/rebased with a new SHA (`--no-patch-id` disables diff matching if needed).
- **Flexible file & stream inputs:** Accepts standard `git log`, `git log --oneline` (with or without `--graph`/`--decorate`), or raw SHA lists via `--file-include` / `--file-exclude` (including `-` for `stdin`).
- **Pipe-safe streams:** Emits strictly 40-character commit SHAs to `stdout` and sends warnings/errors to `stderr`.

## Installation & Development (`uv`)

```bash
# Sync environment
uv sync

# Show full CLI help and Git integration recipes
uv run cleanup --help

# Run automated test suite
uv run pytest -v
```

## Usage Examples

### 1. Rebuild a clean branch excluding a faulty branch (`d`)

Suppose `master` has diverged into:
- `d` — dirty branch introducing broken commits,
- `a` — healthy branch created from `master`,
- `b` — branch created from `d` containing some commits from `d` plus healthy commits,
- `c` — healthy branch created from `master` that later merged `d`.

Create a new branch from `master` and cherry-pick all healthy commits across branches while purging `d`:

```bash
git -C /path/to/repo checkout -b clean-integration master
uv run cleanup -r /path/to/repo -m master -i "*" -e "d" \
  | xargs -r git -C /path/to/repo cherry-pick
```

Portable POSIX shell alternative (if `xargs -r` is unavailable):

```bash
commits=$(uv run cleanup -r /path/to/repo -m master -i "*" -e "d")
[ -n "$commits" ] && git -C /path/to/repo cherry-pick $commits
```

### 2. Filter using `git log` commit files

`--file-include` (`-fi`) and `--file-exclude` (`-fe` / `--file-purge` `-fp`) accept full `git log`, `git log --oneline`, or raw commit SHA files:

```bash
# Generate candidate and purge lists using any git log format
git -C /path/to/repo log master..c > include.log
git -C /path/to/repo log --oneline master..d > purge.log

# Filter and replay onto a fresh branch
git -C /path/to/repo checkout -b clean-c master
uv run cleanup -r /path/to/repo -m master -fi include.log -fe purge.log \
  | xargs -r git -C /path/to/repo cherry-pick
```

### CLI Options

| Flag | Description |
| --- | --- |
| `-r`, `--repo PATH` | Path to target Git repository (default: `.`) |
| `-m`, `--master BRANCH` | Base branch/revision (default: `master`) |
| `-i`, `--include GLOB` | Include commits ahead of `--master` from matching branches (repeatable) |
| `-fi`, `--file-include FILE` | Include commits listed in `FILE` or `-` for `stdin` (repeatable) |
| `-e`, `--exclude`, `-p`, `--purge GLOB` | Purge commits ahead of `--master` from matching branches (repeatable) |
| `-fe`, `--file-exclude`, `-fp`, `--file-purge FILE` | Purge commits listed in `FILE` or `-` for `stdin` (repeatable) |
| `-R`, `--remotes` | Also match unprefixed branch globs against `refs/remotes/*` |
| `--no-patch-id` | Match strictly by commit SHA without `git patch-id` diff matching |
