"""Order-preserving NumPy set operations for filtering Git commit sequences."""

from __future__ import annotations

from collections.abc import Sequence

import numpy as np
from numpy.typing import NDArray

StrArray = NDArray[np.str_]


def _to_1d_str_array(values: StrArray | Sequence[str]) -> StrArray:
    """Convert a sequence or NumPy array of strings into a flattened 1D ``np.str_`` array."""
    if isinstance(values, np.ndarray):
        return values.astype(np.str_, copy=False).reshape(-1)
    if isinstance(values, (str, bytes)):
        raise TypeError("Expected a sequence or 1D ndarray of commit strings, not a bare string.")
    return np.asarray(list(values), dtype=np.str_).reshape(-1)


class Set:
    """Filter candidate commits against excluded commits while preserving input order.

    Unlike :func:`numpy.setdiff1d`, which sorts its output lexicographically and would
    scramble Git's topological parent-before-child commit order, :class:`Set` uses
    first-seen index sorting and vectorized boolean masking (:func:`numpy.isin`) across
    both commit SHAs and optional ``git patch-id`` digests.
    """

    base: StrArray
    exclude: StrArray
    base_patch_ids: StrArray | None
    exclude_patch_ids: StrArray | None

    def __init__(
        self,
        base: StrArray | Sequence[str],
        exclude: StrArray | Sequence[str],
        base_patch_ids: StrArray | Sequence[str] | None = None,
        exclude_patch_ids: StrArray | Sequence[str] | None = None,
    ) -> None:
        """Initialize the commit filter.

        Args:
            base: Candidate commit SHAs ordered oldest-first (topological order).
            exclude: Commit SHAs to purge from ``base``.
            base_patch_ids: Optional ``git patch-id`` values aligned 1-to-1 with ``base``.
                Commits with empty diffs (e.g. ``--allow-empty``) should use ``""``.
            exclude_patch_ids: Optional ``git patch-id`` values to purge. Empty strings
                (``""``) are ignored so unrelated empty commits never collide.

        Raises:
            TypeError: If any input is a bare string instead of a sequence/array.
            ValueError: If ``base_patch_ids`` does not have the same length as ``base``.
        """
        self.base = _to_1d_str_array(base)
        self.exclude = _to_1d_str_array(exclude)

        if (base_patch_ids is None) != (exclude_patch_ids is None):
            raise ValueError(
                "base_patch_ids and exclude_patch_ids must both be provided or both be None."
            )

        if base_patch_ids is not None:
            parsed_base_pids = _to_1d_str_array(base_patch_ids)
            if parsed_base_pids.shape[0] != self.base.shape[0]:
                raise ValueError(
                    f"base_patch_ids length ({parsed_base_pids.shape[0]}) must match "
                    f"base length ({self.base.shape[0]})."
                )
            self.base_patch_ids = parsed_base_pids
        else:
            self.base_patch_ids = None

        self.exclude_patch_ids = (
            _to_1d_str_array(exclude_patch_ids) if exclude_patch_ids is not None else None
        )

    def __repr__(self) -> str:
        """Return an unambiguous developer representation of the filter state."""
        return (
            f"Set(base={self.base!r}, exclude={self.exclude!r}, "
            f"base_patch_ids={self.base_patch_ids!r}, "
            f"exclude_patch_ids={self.exclude_patch_ids!r})"
        )

    def __str__(self) -> str:
        """Return a human-readable summary of candidate and excluded commit counts."""
        return f"Set(candidates={self.base.size}, excluded={self.exclude.size})"

    @staticmethod
    def deduplicate_preserving_order(values: StrArray | Sequence[str]) -> StrArray:
        """Return unique string elements in their original first-seen order."""
        arr = _to_1d_str_array(values)
        if arr.size == 0:
            return arr
        _, first_indices = np.unique(arr, return_index=True)
        return arr[np.sort(first_indices)]

    def process(self) -> StrArray:
        """Return deduplicated ``base`` commits not matched by ``exclude`` SHA or patch-id.

        Returns:
            StrArray: 1D ``np.str_`` array of surviving commit SHAs in original order.
        """
        if self.base.size == 0:
            return np.array([], dtype=np.str_)

        _, first_indices = np.unique(self.base, return_index=True)
        ordered_indices = np.sort(first_indices)
        candidates: StrArray = self.base[ordered_indices]

        keep_mask = ~np.isin(candidates, self.exclude)

        if (
            self.base_patch_ids is not None
            and self.exclude_patch_ids is not None
            and self.exclude_patch_ids.size > 0
        ):
            candidate_pids: StrArray = self.base_patch_ids[ordered_indices]
            non_empty_excluded_pids: StrArray = self.exclude_patch_ids[
                self.exclude_patch_ids != ""
            ]
            if non_empty_excluded_pids.size > 0:
                has_pid = candidate_pids != ""
                pid_purged = has_pid & np.isin(candidate_pids, non_empty_excluded_pids)
                keep_mask &= ~pid_purged

        return candidates[keep_mask]
