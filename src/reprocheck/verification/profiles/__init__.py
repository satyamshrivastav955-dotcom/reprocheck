"""Verification profile registry.

Importing this package registers every built-in profile.  The core asks the registry
(``get_profile`` / ``all_profiles``) instead of comparing profile names.
"""

from __future__ import annotations

from . import builtin as _builtin  # noqa: F401  (registration side effect)
from . import generic as _generic  # noqa: F401
from . import jvm as _jvm  # noqa: F401
from . import native as _native  # noqa: F401
from .base import PlanOptions, ProfileSpec, all_profiles, get_profile, register, resolve_name

__all__ = [
    "PlanOptions",
    "ProfileSpec",
    "all_profiles",
    "get_profile",
    "register",
    "resolve_name",
]
