"""CLI entry point for filtering healthy Git commits ahead of a base branch."""

from __future__ import annotations

import argparse
import contextlib
import sys
from collections.abc import Sequence
from typing import TextIO

import numpy as np

from cleanup.processor import CleanupError, Git, Set

_DESCRIPTION = """\
Compute an ordered, deduplicated list of healthy Git commits ahead of a base
branch (such as 'master'), ready to pipe directly into 'git cherry-pick'.

How filtering works:
  1. Collects non-merge commits (--no-merges) ahead of --master from matching
     --include branch globs and/or --file-include commit files.
  2. Collects commits to purge from matching --exclude/--purge branch globs
     and/or --file-exclude/--file-purge commit files.
  3. Removes purged commits by both commit SHA and 'git patch-id --stable'
     (catching branched, merged, and cherry-picked/rebased copies automatically)
     while preserving oldest-first topological order (--topo-order --reverse).
"""

_EPILOG = """\
Git integration & usage examples:

  1) Filter branches by glob and create a clean branch via git cherry-pick:
       git -C /path/to/repo checkout -b clean-branch master
       cleanup -r /path/to/repo -m master -i "feat/*" -i "fix/*" -e "feat/bad-*" \\
         | xargs -r git -C /path/to/repo cherry-pick

     Portable POSIX shell alternative (works even without GNU 'xargs -r'):
       commits=$(cleanup -r /path/to/repo -m master -i "*" -e "dirty-branch")
       [ -n "$commits" ] && git -C /path/to/repo cherry-pick $commits

  2) Generate commit list files with 'git log' (any of these formats work):
       # Full git log output (merges and message bodies are handled automatically):
       git -C /path/to/repo log master..feat/candidate > include.log

       # Compact one-line log:
       git -C /path/to/repo log --oneline master..feat/dirty > purge.log

       # Raw commit SHAs:
       git -C /path/to/repo log --no-merges --format=%H master..feat/other >> include.log

     Run cleanup using the generated files (or '-' for stdin):
       cleanup -r /path/to/repo -m master -fi include.log -fe purge.log \\
         | xargs -r git -C /path/to/repo cherry-pick

  3) Combine branch globs and commit list files in a single pass:
       git -C /path/to/repo log --oneline -n 3 feat/hotfix \\
         | cleanup -r /path/to/repo -m master -i "release/*" -fi - -p "feat/broken-*"
"""


def build_parser() -> argparse.ArgumentParser:
    """Construct and return the CLI :class:`argparse.ArgumentParser`."""
    arg_parser = argparse.ArgumentParser(
        prog="cleanup",
        description=_DESCRIPTION,
        epilog=_EPILOG,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )

    repo_group = arg_parser.add_argument_group("Repository & Base")
    repo_group.add_argument(
        "--repo",
        "-r",
        type=str,
        default=".",
        metavar="PATH",
        help="Path to the target Git repository (default: current directory '.').",
    )
    repo_group.add_argument(
        "--master",
        "-m",
        type=str,
        default="master",
        metavar="BRANCH",
        help="Base branch or revision; only commits ahead of this ref are considered (default: 'master').",
    )

    inc_group = arg_parser.add_argument_group("Inclusion Sources (at least one required)")
    inc_group.add_argument(
        "--include",
        "-i",
        action="append",
        default=[],
        metavar="GLOB",
        help="Include commits ahead of --master from branches matching GLOB (repeatable, e.g. -i 'feat/*').",
    )
    inc_group.add_argument(
        "--file-include",
        "-fi",
        action="append",
        default=[],
        metavar="FILE",
        help="Include commits listed in FILE ('git log', '--oneline', or raw SHAs; '-' reads stdin; repeatable).",
    )

    exc_group = arg_parser.add_argument_group("Purge / Exclusion Sources (optional)")
    exc_group.add_argument(
        "--exclude",
        "-e",
        "--purge",
        "-p",
        dest="exclude",
        action="append",
        default=[],
        metavar="GLOB",
        help="Purge commits ahead of --master coming from branches matching GLOB (repeatable).",
    )
    exc_group.add_argument(
        "--file-exclude",
        "-fe",
        "--file-purge",
        "-fp",
        dest="file_exclude",
        action="append",
        default=[],
        metavar="FILE",
        help="Purge commits listed in FILE ('git log', '--oneline', or raw SHAs; '-' reads stdin; repeatable).",
    )

    opt_group = arg_parser.add_argument_group("Matching Options")
    opt_group.add_argument(
        "--remotes",
        "-R",
        action="store_true",
        help="Also match unprefixed --include/--exclude globs against remote-tracking branches (refs/remotes/*).",
    )
    opt_group.add_argument(
        "--no-patch-id",
        action="store_true",
        help="Purge commits strictly by exact commit SHA (skip automatic 'git patch-id' diff matching).",
    )

    return arg_parser


# Module-level parser instance exposed for introspection/compatibility.
parser: argparse.ArgumentParser = build_parser()


def run(
    argv: Sequence[str] | None = None,
    *,
    stdin: TextIO | None = None,
    stdout: TextIO | None = None,
    stderr: TextIO | None = None,
) -> int:
    """Execute the ``cleanup`` CLI workflow and return a POSIX exit code.

    Args:
        argv: Command-line arguments (defaults to ``sys.argv[1:]`` when ``None``).
        stdin: Input stream used when ``'-'`` is passed to ``--file-include`` or ``--file-exclude``.
        stdout: Output stream receiving newline-delimited 40-char commit SHAs.
        stderr: Diagnostic stream receiving warnings and error messages.

    Returns:
        ``0`` on success, ``2`` on invalid CLI arguments, or ``1`` on Git/file errors.
    """
    in_stream: TextIO = sys.stdin if stdin is None else stdin
    out_stream: TextIO = sys.stdout if stdout is None else stdout
    err_stream: TextIO = sys.stderr if stderr is None else stderr

    arg_parser = build_parser()
    with contextlib.redirect_stdout(out_stream), contextlib.redirect_stderr(err_stream):
        try:
            args = arg_parser.parse_args(list(argv) if argv is not None else None)

            include_patterns: list[str] = list(args.include)
            file_includes: list[str] = list(args.file_include)
            exclude_patterns: list[str] = list(args.exclude)
            file_excludes: list[str] = list(args.file_exclude)

            if not include_patterns and not file_includes:
                arg_parser.error(
                    "at least one inclusion source is required (--include/-i and/or --file-include/-fi)."
                )

            stdin_uses = sum(1 for item in [*file_includes, *file_excludes] if item == "-")
            if stdin_uses > 1:
                arg_parser.error(
                    "stdin ('-') can only be used once across --file-include and --file-exclude."
                )
        except SystemExit as exc:
            return int(exc.code) if isinstance(exc.code, int) else 1

    try:
        try:
            cached_stdin: str | None = in_stream.read() if stdin_uses == 1 else None
        except (OSError, UnicodeError) as exc:
            raise CleanupError(f"Could not read commit list from stdin: {exc}") from exc

        git = Git(args.repo)
        master_sha = git.resolve_commit(args.master)

        inc_refs, unmatched_inc = git.match_branches(
            include_patterns,
            include_remotes=bool(args.remotes),
        )
        for pat in unmatched_inc:
            print(f"warning: --include pattern {pat!r} matched no branches.", file=err_stream)

        exc_refs, unmatched_exc = git.match_branches(
            exclude_patterns,
            include_remotes=bool(args.remotes),
        )
        for pat in unmatched_exc:
            print(f"warning: --exclude pattern {pat!r} matched no branches.", file=err_stream)

        inc_file_commits: list[str] = []
        for file_arg in file_includes:
            inc_file_commits.extend(
                git.parse_commit_file(file_arg, stdin_text=cached_stdin if file_arg == "-" else None)
            )

        exc_file_commits: list[str] = []
        for file_arg in file_excludes:
            exc_file_commits.extend(
                git.parse_commit_file(file_arg, stdin_text=cached_stdin if file_arg == "-" else None)
            )

        included_commits = git.collect_included_commits(
            master_sha=master_sha,
            branch_refs=inc_refs,
            file_commits=inc_file_commits,
        )
        if included_commits.size == 0:
            return 0

        excluded_commits = git.collect_excluded_commits(
            master_sha=master_sha,
            branch_refs=exc_refs,
            file_commits=exc_file_commits,
        )

        base_pids: list[str] | None = None
        exclude_pids: list[str] | None = None
        if not args.no_patch_id and excluded_commits.size > 0:
            all_shas = np.concatenate([included_commits, excluded_commits])
            patch_map = git.compute_patch_ids(all_shas)
            base_pids = [patch_map.get(sha, "") for sha in included_commits.tolist()]
            exclude_pids = [patch_map.get(sha, "") for sha in excluded_commits.tolist()]

        healthy_commits = Set(
            base=included_commits,
            exclude=excluded_commits,
            base_patch_ids=base_pids,
            exclude_patch_ids=exclude_pids,
        ).process()

        if healthy_commits.size > 0:
            try:
                out_stream.write("\n".join(healthy_commits.tolist()) + "\n")
                out_stream.flush()
            except BrokenPipeError:
                return 0

        return 0
    except CleanupError as exc:
        print(f"error: {exc}", file=err_stream)
        return 1


def main() -> None:
    """CLI script entry point invoked by ``cleanup``."""
    raise SystemExit(run())


__all__ = ["CleanupError", "Git", "Set", "build_parser", "main", "parser", "run"]
