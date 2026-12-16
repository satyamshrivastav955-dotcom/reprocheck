"""Bounded optional history that never stores recognizable credential input."""

from collections.abc import Iterable
from os import fsdecode
from pathlib import Path

from prompt_toolkit.history import FileHistory

from ..verification.redaction import redact_sensitive_text

MAX_HISTORY_BYTES = 1024 * 1024


class SafeFileHistory(FileHistory):
    """Skip sensitive commands rather than replaying unusable redacted commands.

    Existing history is not rewritten. Detection is heuristic; users must never
    enter credentials. Files over the limit are neither read nor extended.
    """

    def _within_limit(self) -> bool:
        try:
            path = Path(fsdecode(self.filename))
            return not path.is_symlink() and path.stat().st_size <= MAX_HISTORY_BYTES
        except FileNotFoundError:
            return True
        except OSError:
            return False

    def append_string(self, string: str) -> None:
        if (
            len(string.encode("utf-8")) <= 4096
            and redact_sensitive_text(string) == string
            and self._within_limit()
        ):
            super().append_string(string)

    def load_history_strings(self) -> Iterable[str]:
        if self._within_limit():
            for string in super().load_history_strings():
                if len(string.encode("utf-8")) <= 4096 and redact_sensitive_text(string) == string:
                    yield string
