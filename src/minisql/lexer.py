"""Step 1: cut the query text into tokens."""

from __future__ import annotations

import re
from dataclasses import dataclass

from .errors import SqlError


@dataclass(frozen=True, slots=True)
class Token:
    kind: str  # "word", "name" (a quoted name), "number", "string", "symbol" or "end"
    text: str
    pos: int

    @property
    def upper(self) -> str:
        """The keyword this could be. A quoted name is never a keyword."""
        return self.text.upper() if self.kind == "word" else ""


PATTERN = re.compile(
    r"""
    (?P<space>\s+|--[^\n]*|/\*.*?\*/)
  | (?P<number>(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?)
  | (?P<word>[^\W\d]\w*)
  | (?P<name>"(?:[^"]|"")+")
  | (?P<string>'(?:[^']|'')*')
  | (?P<symbol><>|!=|<=|>=|\|\||::|//|[-+*/%(),.;<>=^])
    """,
    re.VERBOSE | re.DOTALL,
)


def tokenize(sql: str) -> list[Token]:
    tokens: list[Token] = []
    pos = 0
    while pos < len(sql):
        match = PATTERN.match(sql, pos)
        if match is None:
            if sql[pos] in "'\"":
                raise SqlError(f"This quote {sql[pos]} is never closed", pos)
            raise SqlError(f"Unexpected character {sql[pos]!r}", pos)
        kind = str(match.lastgroup)
        text = match.group()
        if kind == "name" or kind == "string":
            quote = text[0]
            text = text[1:-1].replace(quote * 2, quote)
        if kind != "space":
            tokens.append(Token(kind, text, pos))
        pos = match.end()
    tokens.append(Token("end", "", len(sql)))
    return tokens
