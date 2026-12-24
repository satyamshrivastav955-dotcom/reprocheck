"""Evaluate the ``${{ ... }}`` expressions of GitHub workflows.

Only facts that hold for a fresh Linux machine are known.  Anything else, such as a
secret or the output of another step, is :data:`UNKNOWN`, and unknown never becomes a
guess: ``unknown && false`` is false, but ``unknown || false`` stays unknown.
"""

from __future__ import annotations

import fnmatch
import json
import re
from collections.abc import Mapping
from typing import Any, Final


class _Unknown:
    def __repr__(self) -> str:
        return "UNKNOWN"


UNKNOWN: Final = _Unknown()

_TOKEN: Final = re.compile(
    r"""\s*(?:
        (?P<string>'(?:[^']|'')*')
      | (?P<number>-?\d+(?:\.\d+)?(?![\w.]))
      | (?P<name>[A-Za-z_][\w-]*)
      | (?P<operator>&&|\|\||==|!=|<=|>=|[<>!()\[\].,*])
    )""",
    re.VERBOSE,
)
_EMBEDDED: Final = re.compile(r"\$\{\{(.*?)\}\}", re.DOTALL)


def _tokens(text: str) -> list[tuple[str, str]]:
    found: list[tuple[str, str]] = []
    position = 0
    text = text.strip()
    while position < len(text):
        match = _TOKEN.match(text, position)
        if match is None or match.lastgroup is None:
            raise ValueError("not an expression")
        found.append((match.lastgroup, match[match.lastgroup]))
        position = match.end()
        while position < len(text) and text[position].isspace():
            position += 1
    return found


def truthy(value: Any) -> bool | _Unknown:
    if isinstance(value, _Unknown):
        return value
    if isinstance(value, str):
        # YAML types are not kept, so the words count as their values.
        return value.lower() not in {"", "false", "0", "null"}
    return bool(value)


def _text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return value if isinstance(value, str) else json.dumps(value)


class _Parser:
    def __init__(self, text: str, facts: Mapping[str, Any]) -> None:
        self.tokens = _tokens(text)
        self.at = 0
        self.facts = facts

    def _peek(self) -> str:
        return self.tokens[self.at][1] if self.at < len(self.tokens) else ""

    def _take(self, expected: str | None = None) -> tuple[str, str]:
        if self.at >= len(self.tokens):
            raise ValueError("an expression ends too early")
        token = self.tokens[self.at]
        if expected is not None and token[1] != expected:
            raise ValueError(f"expected {expected}")
        self.at += 1
        return token

    def whole(self) -> Any:
        value = self._or()
        if self.at != len(self.tokens):
            raise ValueError("text follows an expression")
        return value

    def _or(self) -> Any:
        value = self._and()
        while self._peek() == "||":
            self._take()
            other = self._and()
            known = truthy(value)
            if isinstance(known, _Unknown):
                value = other if truthy(other) is True else UNKNOWN
            elif not known:
                value = other
        return value

    def _and(self) -> Any:
        value = self._compare()
        while self._peek() == "&&":
            self._take()
            other = self._compare()
            known = truthy(value)
            if isinstance(known, _Unknown):
                value = other if truthy(other) is False else UNKNOWN
            elif known:
                value = other
        return value

    def _compare(self) -> Any:
        value = self._not()
        while self._peek() in {"==", "!=", "<", ">", "<=", ">="}:
            operator = self._take()[1]
            other = self._not()
            if isinstance(value, _Unknown) or isinstance(other, _Unknown):
                value = UNKNOWN
                continue
            left, right = _text(value).lower(), _text(other).lower()
            if operator in {"==", "!="}:
                value = (left == right) == (operator == "==")
                continue
            try:
                a, b = float(left or 0), float(right or 0)
            except ValueError:
                value = UNKNOWN
                continue
            value = {"<": a < b, ">": a > b, "<=": a <= b, ">=": a >= b}[operator]
        return value

    def _not(self) -> Any:
        if self._peek() == "!":
            self._take()
            known = truthy(self._not())
            return UNKNOWN if isinstance(known, _Unknown) else not known
        return self._value()

    def _value(self) -> Any:
        kind, text = self._take()
        if kind == "string":
            return text[1:-1].replace("''", "'")
        if kind == "number":
            return text
        if text == "(":
            value = self._or()
            self._take(")")
            return value
        if kind != "name":
            raise ValueError(f"unexpected {text}")
        if text in {"true", "false", "null"}:
            return {"true": True, "false": False, "null": None}[text]
        if self._peek() == "(":
            return self._call(text.lower())
        return self._path(self.facts.get(text.lower(), UNKNOWN))

    def _path(self, value: Any) -> Any:
        while self._peek() in {".", "["}:
            if self._take()[1] == ".":
                key: Any = self._take()[1]
            else:
                key = self._or()
                self._take("]")
            if isinstance(value, _Unknown) or isinstance(key, _Unknown) or key == "*":
                value = UNKNOWN
            elif isinstance(value, Mapping):
                names = {str(name).lower(): item for name, item in value.items()}
                value = names.get(_text(key).lower(), names.get("*", ""))
            elif isinstance(value, list) and _text(key).isdigit() and int(key) < len(value):
                value = value[int(key)]
            else:
                value = ""
        return value

    def _call(self, name: str) -> Any:
        self._take("(")
        arguments: list[Any] = []
        while self._peek() != ")":
            arguments.append(self._or())
            if self._peek() == ",":
                self._take()
        self._take(")")
        value = _FUNCTIONS[name](arguments) if name in _FUNCTIONS else UNKNOWN
        return self._path(value)


def _contains(arguments: list[Any]) -> Any:
    if len(arguments) != 2 or UNKNOWN in arguments:
        return UNKNOWN
    where, what = arguments
    if isinstance(where, list):
        return _text(what).lower() in {_text(item).lower() for item in where}
    return _text(what).lower() in _text(where).lower()


def _from_json(arguments: list[Any]) -> Any:
    if len(arguments) != 1 or not isinstance(arguments[0], str):
        return UNKNOWN
    try:
        return json.loads(arguments[0])
    except ValueError:
        return UNKNOWN


def _format(arguments: list[Any]) -> Any:
    if not arguments or UNKNOWN in arguments:
        return UNKNOWN
    values = [_text(item) for item in arguments[1:]]
    return re.sub(
        r"\{(\d+)\}",
        lambda match: values[int(match[1])] if int(match[1]) < len(values) else "",
        _text(arguments[0]),
    )


def _edge(arguments: list[Any], *, start: bool) -> Any:
    if len(arguments) != 2 or UNKNOWN in arguments:
        return UNKNOWN
    text, part = (_text(item).lower() for item in arguments)
    return text.startswith(part) if start else text.endswith(part)


_FUNCTIONS: Final[dict[str, Any]] = {
    "contains": _contains,
    "startswith": lambda items: _edge(items, start=True),
    "endswith": lambda items: _edge(items, start=False),
    "format": _format,
    "fromjson": _from_json,
    "tojson": lambda items: UNKNOWN if UNKNOWN in items else json.dumps(items[0]),
    "always": lambda items: True,
    "success": lambda items: True,
    "failure": lambda items: False,
    "cancelled": lambda items: False,
    "hashfiles": lambda items: "0",
}


def evaluate(text: str, facts: Mapping[str, Any]) -> Any:
    """The value of one expression, or :data:`UNKNOWN`."""

    match = _EMBEDDED.fullmatch(text.strip())
    try:
        return _Parser(match[1] if match else text, facts).whole()
    except (ValueError, RecursionError, TypeError, IndexError):
        return UNKNOWN


def condition(text: Any, facts: Mapping[str, Any]) -> bool | _Unknown:
    """The truth of an ``if:`` line; an absent line is true."""

    if not isinstance(text, str) or not text.strip():
        return True
    if _EMBEDDED.search(text) and not _EMBEDDED.fullmatch(text.strip()):
        # "${{ a }} == 'b'" mixes both forms; the text inside is one expression.
        text = _EMBEDDED.sub(lambda match: f"({match[1].strip()})", text)
    return truthy(evaluate(text, facts))


def substitute(text: str, facts: Mapping[str, Any]) -> tuple[str, bool]:
    """Fill in every ``${{ ... }}``; the flag tells whether all were known."""

    complete = True

    def replace(match: re.Match[str]) -> str:
        nonlocal complete
        value = evaluate(match[1], facts)
        if isinstance(value, _Unknown):
            complete = False
            return ""
        return _text(value)

    return _EMBEDDED.sub(replace, text), complete


def matches(name: str, *patterns: str) -> bool:
    return any(fnmatch.fnmatchcase(name.lower(), pattern) for pattern in patterns)


__all__ = ["UNKNOWN", "condition", "evaluate", "matches", "substitute", "truthy"]
