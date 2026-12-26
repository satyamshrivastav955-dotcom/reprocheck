"""Plain web pages: nothing runs, but every file they use has to be there."""

from __future__ import annotations

import posixpath
import re
import time
from collections.abc import Iterator
from html.parser import HTMLParser
from typing import Final
from urllib.parse import unquote, urlsplit

from .causes import HOME_PATH, Cause, case_edits
from .facts import Facts
from .languages.base import plural
from .plan import Part
from .runner import PartReport, Result, Verdict, Watch
from .tree import Tree

_LINKS: Final[dict[str, tuple[str, ...]]] = {
    "a": ("href",),
    "audio": ("src",),
    "embed": ("src",),
    "iframe": ("src",),
    "image": ("href", "xlink:href"),
    "img": ("src", "srcset"),
    "input": ("src",),
    "link": ("href",),
    "object": ("data",),
    "script": ("src",),
    "source": ("src", "srcset"),
    "track": ("src",),
    "video": ("src", "poster"),
}
_IGNORED: Final = re.compile(
    r"(?:^|/)(?:node_modules|bower_components|vendor|dist|build|docs?/_build|_site|coverage|\.\w+)/"
)


class _Links(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.found: list[tuple[str, int]] = []
        self.base = ""
        self._style = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        values = {name: value for name, value in attrs if value}
        line = self.getpos()[0]
        if tag == "base" and "href" in values:
            self.base = values["href"] or ""
        self._style = tag == "style"
        if tag == "link" and re.search(r"preconnect|dns-prefetch", values.get("rel") or ""):
            return
        for name in _LINKS.get(tag, ()):
            value = values.get(name) or ""
            if name == "srcset":
                items = [part.split()[0] for part in value.split(",") if part.strip()]
            else:
                items = [value] if value else []
            self.found += [(item, line) for item in items]
        for address in _style_links(values.get("style") or ""):
            self.found.append((address[0], line))

    def handle_data(self, data: str) -> None:
        if self._style:
            line = self.getpos()[0]
            self.found += [(name, line + offset - 1) for name, offset in _style_links(data)]
            self._style = False


def _style_links(text: str) -> Iterator[tuple[str, int]]:
    """``(address, line)`` of everything a style sheet loads."""

    text = re.sub(r"/\*.*?\*/", lambda m: "\n" * m[0].count("\n"), text, flags=re.DOTALL)
    for match in re.finditer(r"url\(\s*(['\"]?)([^'\")]+)\1\s*\)|@import\s+['\"]([^'\"]+)", text):
        yield (match[2] or match[3]).strip(), text.count("\n", 0, match.start()) + 1


def _local(address: str) -> str | None:
    """The path of an address in the same site, or ``None`` for anything else."""

    if not address or address.startswith(("#", "//", "{", "<", "$", "?")) or "{{" in address:
        return None
    if re.match(r"[a-zA-Z][a-zA-Z0-9+.-]*:", address):
        return None
    path = unquote(urlsplit(address).path)
    return path or None


def _pages(facts: Facts) -> Iterator[tuple[str, list[tuple[str, int]], str]]:
    for path in facts.here.match("manifest.json"):
        links = _extension(facts.here.text(path) or "")
        if links and not _IGNORED.search(path):
            yield path, links, ""
    for path in facts.here.match("*.html", "*.htm", "*.css"):
        if _IGNORED.search(path):
            continue
        text = facts.here.text(path)
        if text is None:
            continue
        if path.endswith(".css"):
            yield path, list(_style_links(text)), ""
            continue
        parser = _Links()
        parser.feed(text)
        parser.close()
        yield path, parser.found, parser.base


def _extension(text: str) -> list[tuple[str, int]]:
    """The files that the manifest of a browser extension names."""

    if '"manifest_version"' not in text:
        return []
    found = []
    for match in re.finditer(r"\"([\w./ -]+\.(?:js|css|html|png|svg|json))\"\s*([,}\]]|$)", text):
        found.append((match[1], text.count("\n", 0, match.start()) + 1))
    return found


def broken_links(facts: Facts) -> list[Cause]:
    """One cause for every file that a page uses and nobody else receives."""

    found: dict[str, Cause] = {}
    here = facts.here
    for page, links, base in _pages(facts):
        if _local(base) is None and base:
            continue
        for address, line in links:
            where = f"{here.full(page)}:{line}"
            home = HOME_PATH.search(address)
            if home or address.lower().startswith("file:"):
                found.setdefault(
                    address,
                    Cause(
                        "own-path",
                        f"{where} uses {address[:100]}, a file on one person's computer.",
                        fix=("Copy the file into the project and use its short name.",),
                        where=where,
                        subject=address,
                    ),
                )
                continue
            path = _local(address)
            if path is None:
                continue
            start = "" if path.startswith("/") else posixpath.dirname(page)
            target = posixpath.normpath(posixpath.join(start, path.lstrip("/")))
            choices = [target, f"public/{target}", f"static/{target}", f"src/{target}"]
            choices += [f"{target}/index.html", f"{target}.html"]
            if target in {".", ""} or any(here.has(choice) for choice in choices):
                continue
            if target.startswith("../"):
                full = here.full(target)
                if facts.tree.has(full):
                    continue
            if _written(facts, target):
                continue
            cause = _cause(facts, where, address, here.full(target))
            found.setdefault(cause.subject, cause)
    return list(found.values())


def _written(facts: Facts, target: str) -> bool:
    """Whether a workflow or a script of the project makes this file."""

    if "." not in posixpath.basename(target):
        return False
    output = re.compile(
        rf"(?:>|\s-o|--out\S*|\btee\b)[ =]*['\"]?(?:\./)?{re.escape(target)}(?![\w.-])"
    )
    return any(
        output.search(facts.tree.text(path) or "")
        for path in facts.tree.entries
        if re.match(
            r"(?:.*/)?(?:(?:scripts?|tools|ci|\.github/workflows)/[^/]+|[Mm]akefile|package\.json)$",
            path,
        )
    )


def _cause(facts: Facts, where: str, address: str, target: str) -> Cause:
    absent = facts.absent([target])
    if absent is not None and absent.reason == "case":
        return Cause(
            "letter-case",
            f"{where} uses {address}, but the file is named {absent.actual}.",
            details=("Windows and macOS ignore the difference between a and A. Servers do not.",),
            fix=(f"Write the name exactly as the file has it: {absent.actual}",),
            where=where,
            subject=target,
            edits=case_edits(where, address, absent.actual),
        )
    if absent is not None and absent.reason == "left out":
        shown = absent.actual.rstrip("/")
        rule = absent.rule
        return Cause(
            "not-committed",
            f"{where} uses {address}, but {shown} is not in git.",
            details=(f"{rule.file} line {rule.line} excludes it: {rule.pattern}",)
            if rule and rule.file
            else ("It exists on this computer only.",),
            fix=(f"git add {'-f ' if rule else ''}{shown}",),
            where=where,
            subject=shown,
        )
    return Cause(
        "missing-file",
        f"{where} uses {address}, which is not in the project.",
        fix=(f"Add {target}, or correct the name.",),
        where=where,
        subject=target,
    )


def check_pages(tree: Tree, part: Part, watch: Watch) -> PartReport:
    """Look up every local file that the pages use."""

    started = time.monotonic()
    report = PartReport(part, "none")
    facts = Facts(tree, part.folder)
    pages = [path for path in facts.here.match("*.html", "*.htm") if not _IGNORED.search(path)]
    text = f"{plural(len(pages), 'page')} and the files they use"
    watch.begin("files", text)
    causes = broken_links(facts)
    result = Result(
        "files", text, "failed" if causes else "ok", time.monotonic() - started, source="HTML files"
    )
    if causes:
        result.note = f"{len(causes)} missing"
        result.output = "\n".join(cause.headline for cause in causes)
    report.results.append(result)
    watch.end(result)
    report.causes = causes
    if not causes:
        report.verdict = Verdict.WORKS
        report.headline = "Every file that the pages use is there."
        return report
    report.verdict = Verdict.BROKEN
    only_here = any(cause.id in {"not-committed", "letter-case", "own-path"} for cause in causes)
    report.headline = (
        "Works here, fails for everyone else."
        if tree.own and only_here
        else "The pages use files that are not there."
    )
    return report


__all__ = ["broken_links", "check_pages"]
