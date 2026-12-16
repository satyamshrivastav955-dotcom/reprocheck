"""Read the part of YAML that project files use, without a dependency.

Every scalar is returned as text, so ``3.10`` stays ``3.10`` and ``on`` stays ``on``.
Merge keys (``<<``) are applied.  Anything outside the supported part raises
``ValueError``; callers treat the file as unreadable instead of guessing.
"""

from __future__ import annotations

import re
from typing import Any, Final

_MAX_DEPTH: Final[int] = 60
_KEY: Final = re.compile(
    r"""(?: "(?P<double>(?:[^"\\]|\\.)*)" | '(?P<single>(?:[^']|'')*)'
        | (?P<plain>(?![\[\]{},#&*!|>'"%@`]|[-?](?:\s|$)) (?:(?!\s\#|:(?:\s|$)).)+?) )
        \s*:(?=\s|$)""",
    re.VERBOSE,
)
_PROPERTY: Final = re.compile(r"([&!])([^\s\[\]{},]*)(?:\s+|$)")
_COMMENT: Final = re.compile(r"(?:^|\s)#.*$")
_ESCAPES: Final[dict[str, str]] = {
    "0": "\0",
    "a": "\a",
    "b": "\b",
    "t": "\t",
    "\t": "\t",
    "n": "\n",
    "v": "\v",
    "f": "\f",
    "r": "\r",
    "e": "\x1b",
    " ": " ",
    '"': '"',
    "/": "/",
    "\\": "\\",
    "N": "\x85",
    "_": "\xa0",
    "L": "\u2028",
    "P": "\u2029",
}


def parse_yaml(text: str) -> Any:
    """The first document in ``text``."""

    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    start = 0
    for index, line in enumerate(lines):
        if line.startswith("---") and line[3:].strip().split("#")[0] == "":
            start = index + 1
            break
        if line.strip() and not line.lstrip().startswith("#") and not line.startswith("%"):
            break
    end = next(
        (i for i in range(start, len(lines)) if re.match(r"(?:---|\.\.\.)(?:\s|$)", lines[i])),
        len(lines),
    )
    reader = _Reader(lines[start:end])
    value = reader.block(0)
    if reader.more():
        raise ValueError(f"unexpected text at line {start + reader.at + 1}")
    return value


def _indent(line: str) -> int:
    return len(line) - len(line.lstrip(" "))


def _is_item(text: str) -> bool:
    return text == "-" or text.startswith("- ")


def _unescape(text: str) -> str:
    def replace(match: re.Match[str]) -> str:
        code = match.group(1)
        if code[0] in "xuU":
            return chr(int(code[1:], 16))
        return _ESCAPES[code]

    try:
        return re.sub(r"\\(x[0-9a-fA-F]{2}|u[0-9a-fA-F]{4}|U[0-9a-fA-F]{8}|.)", replace, text)
    except KeyError as error:
        raise ValueError("unknown escape in a quoted value") from error


def _fold(parts: list[str]) -> str:
    """Join the lines of a flowing scalar: one break is a space, more are newlines."""

    result = parts[0].rstrip(" \t") if len(parts) > 1 else parts[0]
    empty = 0
    for index, part in enumerate(parts[1:], start=1):
        part = part.strip(" \t") if index < len(parts) - 1 else part.lstrip(" \t")
        if not part and index < len(parts) - 1:
            empty += 1
            continue
        result += "\n" * empty if empty else " "
        result += part
        empty = 0
    return result


def _double(parts: list[str]) -> str:
    """The value of a double-quoted scalar, given its raw lines."""

    joined: list[str] = []
    glue = False
    for index, part in enumerate(parts):
        if index and glue:
            joined[-1] += part.lstrip(" \t")
        else:
            joined.append(part)
        # A backslash at the end of a line joins it to the next one.
        tail = len(joined[-1]) - len(joined[-1].rstrip("\\"))
        glue = index < len(parts) - 1 and tail % 2 == 1
        if glue:
            joined[-1] = joined[-1][:-1]
    return _unescape(_fold(joined))


class _Reader:
    def __init__(self, lines: list[str]) -> None:
        self.lines = lines
        self.at = 0
        self.anchors: dict[str, Any] = {}
        self.depth = 0

    def more(self) -> bool:
        """Move to the next line with content; ``False`` at the end."""

        while self.at < len(self.lines):
            stripped = self.lines[self.at].strip()
            if stripped and not stripped.startswith("#"):
                return True
            self.at += 1
        return False

    # --- block nodes ---------------------------------------------------------------

    def block(self, minimum: int) -> Any:
        """The node on the next lines, when indented by at least ``minimum``."""

        if not self.more():
            return ""
        line = self.lines[self.at]
        indent = _indent(line)
        if indent < minimum:
            return ""
        if line[indent] == "\t":
            raise ValueError("a tab is used for indentation")
        self.depth += 1
        if self.depth > _MAX_DEPTH:
            raise ValueError("nested too deeply")
        try:
            text = line[indent:]
            if _is_item(text):
                return self.sequence(indent)
            if _KEY.match(text):
                return self.mapping(indent)
            return self.value(text, minimum - 1, in_mapping=False)
        finally:
            self.depth -= 1

    def mapping(self, indent: int) -> dict[str, Any]:
        result: dict[str, Any] = {}
        merged: list[Any] = []
        while self.more():
            line = self.lines[self.at]
            current = _indent(line)
            if current < indent or (current == indent and _is_item(line[indent:])):
                break
            match = _KEY.match(line, indent) if current == indent else None
            if match is None:
                raise ValueError("a mapping is not indented evenly")
            if match["double"] is not None:
                key = _unescape(match["double"])
            elif match["single"] is not None:
                key = match["single"].replace("''", "'")
            else:
                key = match["plain"].strip()
            value = self.value(line[match.end() :], indent, in_mapping=True)
            if key == "<<" and match["plain"] is not None:
                merged += value if isinstance(value, list) else [value]
            else:
                result[key] = value
        for extra in merged:
            if isinstance(extra, dict):
                for key, value in extra.items():
                    result.setdefault(key, value)
        return result

    def sequence(self, indent: int) -> list[Any]:
        result: list[Any] = []
        while self.more():
            line = self.lines[self.at]
            current = _indent(line)
            if current > indent:
                raise ValueError("a list is not indented evenly")
            if current < indent or not _is_item(line[indent:]):
                break
            body = line[indent + 1 :]
            column = indent + 1 + _indent(body)
            text = line[column:]
            anchor = None
            while match := _PROPERTY.match(text):
                if match[1] == "&":
                    anchor = match[2]
                column += match.end()
                text = text[match.end() :]
            if _is_item(text) or _KEY.match(text):
                # "- name: x" opens a mapping whose first key stands after the dash.
                self.lines[self.at] = " " * column + text
                value = self.block(column)
            else:
                value = self.value(text, indent, in_mapping=False)
            if anchor is not None:
                self.anchors[anchor] = value
            result.append(value)
        return result

    # --- values --------------------------------------------------------------------

    def value(self, text: str, indent: int, *, in_mapping: bool) -> Any:
        """The value that starts with ``text`` on the current line."""

        text = text.strip()
        anchor = None
        while match := _PROPERTY.match(text):
            if match[1] == "&":
                anchor = match[2]
            text = text[match.end() :]
        if text.startswith("#"):
            text = ""
        node: Any
        if not text:
            self.at += 1
            node = self._below(indent, in_mapping)
        elif text[0] in "|>":
            node = self._literal(text, indent)
        elif text[0] == "*":
            name = _COMMENT.sub("", text[1:]).strip()
            if name not in self.anchors:
                raise ValueError("an alias refers to an unknown anchor")
            node = self.anchors[name]
            self.at += 1
        elif text[0] in "\"'":
            node = self._quoted(text)
        elif text[0] in "[{":
            node = self._flow(text)
        else:
            node = self._plain(text, indent)
        if anchor is not None:
            self.anchors[anchor] = node
        return node

    def _below(self, indent: int, in_mapping: bool) -> Any:
        if in_mapping and self.more():
            line = self.lines[self.at]
            # A list may stand directly under its key, without extra indentation.
            if _indent(line) == indent and _is_item(line[indent:]):
                return self.sequence(indent)
        return self.block(indent + 1)

    def _plain(self, text: str, indent: int) -> str:
        parts = [_COMMENT.sub("", text).rstrip()]
        commented = parts[0] != text.rstrip()
        self.at += 1
        waiting: list[str] = []
        while not commented and self.at < len(self.lines):
            line = self.lines[self.at]
            stripped = line.strip()
            if not stripped:
                waiting.append("")
                self.at += 1
                continue
            if _indent(line) <= indent or stripped.startswith("#"):
                break
            content = _COMMENT.sub("", stripped).rstrip()
            commented = content != stripped
            if re.search(r":(?:\s|$)", content):
                raise ValueError("a value contains a key")
            parts += [*waiting, content]
            waiting = []
            self.at += 1
        if re.search(r":(?:\s|$)", parts[0]):
            raise ValueError("a value contains a key")
        return _fold(parts)

    def _literal(self, header: str, indent: int) -> str:
        match = re.fullmatch(r"([|>])([+-]?)([1-9]?)([+-]?)", _COMMENT.sub("", header).strip())
        if match is None:
            raise ValueError("a text block has an unknown header")
        folded, keep = match[1] == ">", match[2] or match[4]
        self.at += 1
        start = self.at
        width = max(indent, 0) + int(match[3]) if match[3] else 0
        while self.at < len(self.lines):
            line = self.lines[self.at]
            if line.strip(" "):
                current = _indent(line)
                width = width or current
                if current < width or current <= indent:
                    break
            self.at += 1
        lines = [line[width:] if len(line) > width else "" for line in self.lines[start : self.at]]
        while lines and not lines[-1].strip(" "):
            lines.pop()
        trailing = self.at - start - len(lines)
        ending = "\n"
        if self.at == len(self.lines):
            # What follows the last line break is not a line of its own.
            ending = "\n" if trailing else ""
            trailing = max(trailing - 1, 0)
        if not lines:
            return "\n" * trailing if keep == "+" else ""
        result = lines[0]
        empty = 0
        previous = lines[0]
        for line in lines[1:]:
            if not line:
                empty += 1
                continue
            flowing = folded and previous[:1] not in {" ", "\t", ""} and line[0] not in " \t"
            if flowing:
                result += "\n" * empty if empty else " "
            else:
                result += "\n" * (empty + 1)
            result += line
            previous, empty = line, 0
        if keep == "-":
            return result
        return result + ending + ("\n" * trailing if keep == "+" else "")

    def _quoted(self, text: str) -> str:
        quote = text[0]
        pattern = re.compile(r'(?:[^"\\]|\\.)*' if quote == '"' else r"(?:[^']|'')*")
        parts: list[str] = []
        current = text[1:]
        while True:
            match = pattern.match(current)
            assert match is not None
            if match.end() < len(current) and current[match.end()] == quote:
                rest = current[match.end() + 1 :].strip()
                if rest and not rest.startswith("#"):
                    raise ValueError("text follows a quoted value")
                parts.append(match[0])
                self.at += 1
                break
            parts.append(current)
            self.at += 1
            if self.at >= len(self.lines):
                raise ValueError("a quoted value is not closed")
            current = self.lines[self.at]
        return _double(parts) if quote == '"' else _fold(parts).replace("''", "'")

    def _flow(self, text: str) -> Any:
        """A ``[list]`` or ``{mapping}``, which may continue on the next lines."""

        while True:
            flow = _Flow(text, self.anchors)
            try:
                value = flow.node()
            except _Unfinished as error:
                self.at += 1
                if self.at >= len(self.lines):
                    raise ValueError("a bracket is not closed") from error
                text = _without_comment(text) + "\n" + self.lines[self.at]
                continue
            rest = text[flow.at :].strip()
            if rest and not rest.startswith("#"):
                raise ValueError("text follows a closing bracket")
            self.at += 1
            return value


def _without_comment(text: str) -> str:
    """Drop a comment from the last line, unless a quote is open there."""

    head, newline, last = text.rpartition("\n")
    match = re.fullmatch(r"""((?:[^"'#]|(?<=\S)\#|"(?:[^"\\]|\\.)*"|'(?:[^']|'')*')*)\#.*""", last)
    return head + newline + (match[1] if match else last)


class _Unfinished(ValueError):
    """The collection continues on the next line."""


class _Flow:
    def __init__(self, text: str, anchors: dict[str, Any]) -> None:
        self.text = text
        self.at = 0
        self.anchors = anchors
        self.depth = 0

    def _space(self) -> str:
        while self.at < len(self.text) and self.text[self.at] in " \t\n":
            self.at += 1
        if self.at >= len(self.text):
            raise _Unfinished
        return self.text[self.at]

    def node(self) -> Any:
        self.depth += 1
        if self.depth > _MAX_DEPTH:
            raise ValueError("nested too deeply")
        try:
            character = self._space()
            while match := _PROPERTY.match(self.text, self.at):
                self.at = match.end()
                character = self._space()
            if character == "[":
                return self._list()
            if character == "{":
                return self._mapping()
            return self._scalar()
        finally:
            self.depth -= 1

    def _list(self) -> list[Any]:
        self.at += 1
        result: list[Any] = []
        while True:
            character = self._space()
            if character == "]":
                self.at += 1
                return result
            if character == ",":
                self.at += 1
                continue
            value = self.node()
            if self._space() == ":":
                # "[a: b]" is a list holding one small mapping.
                self.at += 1
                value = {value: self.node() if self._space() not in ",]" else ""}
            elif self.text[self.at] not in ",]":
                raise ValueError("a comma is missing in a list")
            result.append(value)

    def _mapping(self) -> dict[str, Any]:
        self.at += 1
        result: dict[str, Any] = {}
        while True:
            character = self._space()
            if character == "}":
                self.at += 1
                return result
            if character == ",":
                self.at += 1
                continue
            key = self._scalar()
            value: Any = ""
            if self._space() == ":":
                self.at += 1
                if self._space() not in ",}":
                    value = self.node()
            if self._space() not in ",}":
                raise ValueError("a comma is missing in a mapping")
            result[str(key)] = value

    def _scalar(self) -> Any:
        character = self.text[self.at]
        if character in "\"'":
            pattern = r'"((?:[^"\\]|\\[\s\S])*)"' if character == '"' else r"'((?:[^']|'')*)'"
            match = re.compile(pattern).match(self.text, self.at)
            if match is None:
                raise _Unfinished
            self.at = match.end()
            parts = match[1].split("\n")
            return _double(parts) if character == '"' else _fold(parts).replace("''", "'")
        match = re.compile(r"(?:(?!:(?:[\s,\[\]{}]|$)|\s\#)[^,\[\]{}\n])+").match(
            self.text, self.at
        )
        if match is None:
            raise ValueError("a value is missing")
        self.at = match.end()
        value = match[0].strip()
        if value.startswith("*"):
            if value[1:] not in self.anchors:
                raise ValueError("an alias refers to an unknown anchor")
            return self.anchors[value[1:]]
        return value


__all__ = ["parse_yaml"]
