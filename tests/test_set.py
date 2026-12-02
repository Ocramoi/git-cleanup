"""Unit tests for the NumPy order-preserving commit Set processor."""

from __future__ import annotations

import numpy as np
import pytest

from cleanup.processor.Set import Set


def test_preserves_topological_input_order_instead_of_sorting_alphabetically() -> None:
    """Surviving commits must stay in exact input order, never sorted by SHA."""
    base = np.array(["ffff001", "2222002", "aaaa003", "0000004"], dtype=np.str_)
    exclude = np.array(["aaaa003"], dtype=np.str_)

    result = Set(base=base, exclude=exclude).process()

    assert result.tolist() == ["ffff001", "2222002", "0000004"]


def test_deduplicates_base_keeping_first_seen_position() -> None:
    """Duplicate candidate SHAs are collapsed at their earliest occurrence."""
    base = ["c3", "c1", "c3", "c2", "c1", "c4"]
    exclude = ["c2"]

    result = Set(base=base, exclude=exclude).process()

    assert result.tolist() == ["c3", "c1", "c4"]


def test_purges_commits_matching_excluded_patch_ids() -> None:
    """Cherry-picked dirty commits with new SHAs are purged via patch-id match."""
    base = ["sha_a1", "sha_cherry_from_d", "sha_a2"]
    base_pids = ["pid_a1", "pid_dirty_d1", "pid_a2"]
    exclude = ["sha_original_d1"]
    exclude_pids = ["pid_dirty_d1"]

    result = Set(
        base=base,
        exclude=exclude,
        base_patch_ids=base_pids,
        exclude_patch_ids=exclude_pids,
    ).process()

    assert result.tolist() == ["sha_a1", "sha_a2"]


def test_empty_patch_ids_never_collide_across_unrelated_empty_commits() -> None:
    """Empty commits (no diff -> '' patch-id) match only by SHA, never '' == ''."""
    base = ["sha_healthy_empty", "sha_dirty_empty", "sha_normal"]
    base_pids = ["", "", "pid_normal"]
    exclude = ["sha_dirty_empty", "sha_other_dirty_empty"]
    exclude_pids = ["", ""]

    result = Set(
        base=base,
        exclude=exclude,
        base_patch_ids=base_pids,
        exclude_patch_ids=exclude_pids,
    ).process()

    assert result.tolist() == ["sha_healthy_empty", "sha_normal"]


def test_handles_empty_base_and_empty_exclude() -> None:
    """Empty arrays return clean 1D string arrays without errors."""
    empty_result = Set(base=[], exclude=["sha1"]).process()
    assert empty_result.dtype.kind == "U"
    assert empty_result.tolist() == []

    untouched = Set(base=["z9", "a1"], exclude=[]).process()
    assert untouched.tolist() == ["z9", "a1"]


def test_raises_value_error_when_base_patch_ids_length_mismatches_base() -> None:
    """base_patch_ids must align 1-to-1 with base commits."""
    with pytest.raises(ValueError, match="base_patch_ids"):
        Set(
            base=["sha1", "sha2"],
            exclude=[],
            base_patch_ids=["pid1"],
            exclude_patch_ids=[],
        )


def test_raises_value_error_when_only_one_side_provides_patch_ids() -> None:
    """Passing exclude_patch_ids without base_patch_ids (or vice versa) must fail explicitly."""
    with pytest.raises(ValueError, match="patch_ids"):
        Set(base=["sha1"], exclude=["sha2"], base_patch_ids=None, exclude_patch_ids=["pid2"])

    with pytest.raises(ValueError, match="patch_ids"):
        Set(base=["sha1"], exclude=["sha2"], base_patch_ids=["pid1"], exclude_patch_ids=None)

