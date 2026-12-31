"""The one kind of error a user sees, with a pointer to the place in the query."""

from __future__ import annotations

from collections.abc import Iterable
from difflib import get_close_matches


class SqlError(Exception):
    """Something is wrong with the query or the data. `pos` is a character offset in the query."""

    def __init__(self, message: str, pos: int | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.pos = pos

    def pretty(self, sql: str) -> str:
        """The message, then the line of the query it is about, with a caret under the place."""
        if self.pos is None:
            return self.message
        pos = min(self.pos, len(sql))
        start = sql.rfind("\n", 0, pos) + 1
        end = sql.find("\n", pos)
        line = sql[start : end if end >= 0 else len(sql)]
        number = sql.count("\n", 0, pos) + 1
        label = f"line {number}: "
        return f"{self.message}\n\n{label}{line}\n{' ' * (len(label) + pos - start)}^"


def suggest(name: str, known: Iterable[str]) -> str:
    """' Did you mean ...?' when a known name is close to the one that was typed."""
    by_lower = {k.lower(): k for k in known}
    close = get_close_matches(name.lower(), by_lower, n=1, cutoff=0.6)
    return f" Did you mean {by_lower[close[0]]}?" if close else ""
