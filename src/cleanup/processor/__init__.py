"""Git plumbing and NumPy set-filtering processors for ``cleanup``."""

from __future__ import annotations

from cleanup.processor.Git import CleanupError, Git
from cleanup.processor.Set import Set, StrArray

__all__ = ["CleanupError", "Git", "Set", "StrArray"]
