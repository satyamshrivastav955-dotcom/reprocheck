"""Languages with one common tool each, described by a table instead of code."""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import Final

from ..plan import Part, Step
from ..tree import Folder
from .base import HOME, Language


@dataclass(frozen=True)
class _Simple:
    """One image, and the usual commands of the language's own tool."""

    name: str
    title: str
    manager: str
    image: str
    manifests: tuple[str, ...]
    suffixes: tuple[str, ...]
    install: str
    build: str
    test: str
    # Files that show there is something to test.
    tests: tuple[str, ...]
    prepare: str = ""
    env: tuple[tuple[str, str], ...] = ()

    def recipe(self, folder: Folder, hint: str = "") -> Part | None:
        source = folder.first(*self.manifests) or next(iter(folder.top(*self.manifests)), "")
        if not source:
            return None
        part = Part(
            folder=folder.path,
            language=self.name,
            runtime=self.title,
            manager=self.manager,
            image=self.image,
            env=dict(self.env),
            programs=(self.build.split()[0],) if self.build else (),
        )
        if self.prepare:
            part.tools.append(self.prepare)
        for name, command in (("install", self.install), ("build", self.build)):
            if command:
                part.steps.append(Step(name, command, source))
        if self.test and folder.match(*self.tests):
            part.steps.append(Step("test", self.test, source))
        if re.search(r"^\s+sdk:\s*flutter\b", folder.text(source) or "", re.MULTILINE):
            part.refusal = "It is a Flutter app, and the Flutter SDK is not available here."
        return part


_TABLE: Final[tuple[_Simple, ...]] = (
    _Simple(
        "elixir",
        "Elixir",
        "Mix",
        "elixir:1.19",
        ("mix.exs",),
        (".ex", ".exs"),
        "mix deps.get",
        "mix compile",
        "mix test",
        ("*_test.exs",),
        prepare="mix local.hex --force && mix local.rebar --force",
        env=(("MIX_HOME", f"{HOME}/.mix"), ("HEX_HOME", f"{HOME}/.hex")),
    ),
    _Simple(
        "dart",
        "Dart",
        "pub",
        "dart:stable",
        ("pubspec.yaml",),
        (".dart",),
        "dart pub get",
        "",
        "dart test",
        ("*_test.dart",),
    ),
    _Simple(
        "swift",
        "Swift",
        "SwiftPM",
        "swift:6.2",
        ("Package.swift",),
        (".swift",),
        "swift package resolve",
        "swift build",
        "swift test",
        ("Tests/*",),
    ),
    _Simple(
        "haskell",
        "Haskell",
        "Cabal",
        "haskell:9",
        ("cabal.project", "*.cabal"),
        (".hs",),
        "cabal update && cabal build all --only-dependencies --enable-tests",
        "cabal build all --enable-tests",
        "cabal test all --test-show-details=direct",
        ("*Spec.hs", "*Test*.hs", "test/*", "tests/*"),
    ),
    _Simple(
        "julia",
        "Julia",
        "Pkg",
        "julia:1",
        ("Project.toml",),
        (".jl",),
        "julia --project=. -e 'using Pkg; Pkg.instantiate()'",
        "",
        "julia --project=. -e 'using Pkg; Pkg.test()'",
        ("test/runtests.jl",),
    ),
    _Simple(
        "perl",
        "Perl",
        "cpanm",
        "perl:5",
        ("cpanfile", "Makefile.PL", "Build.PL"),
        (".pl", ".pm", ".t"),
        "cpanm --quiet --notest --local-lib-contained local --installdeps .",
        "",
        "prove -Ilocal/lib/perl5 -lr t",
        ("t/*",),
    ),
    _Simple(
        "crystal",
        "Crystal",
        "shards",
        "crystallang/crystal:latest",
        ("shard.yml",),
        (".cr",),
        "shards install",
        "",
        "crystal spec",
        ("*_spec.cr",),
    ),
)

_ENGINES: Final[dict[str, Callable[[Folder, str], Part | None]]] = {
    item.name: item.recipe for item in _TABLE
}

OTHER: Final[tuple[Language, ...]] = tuple(
    Language(item.name, item.title, item.manifests, item.suffixes, _ENGINES[item.name])
    for item in _TABLE
)

__all__ = ["OTHER"]
