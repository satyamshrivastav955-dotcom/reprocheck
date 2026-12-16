"""Version requests for languages the two-build experiment does not cover."""

from __future__ import annotations

import json

import pytest

from worksthere.versions import (
    Request,
    dotnet_version,
    php_allows,
    php_version,
    python_version,
    ruby_version,
)


class Texts(dict[str, str]):
    def text(self, name: str) -> str | None:
        return self.get(name)


def _version(request: Request | None) -> str | None:
    return request.version if request else None


@pytest.mark.parametrize(
    ("files", "expected"),
    [
        ({".ruby-version": "3.2.4\n"}, "3.2"),
        ({".ruby-version": "ruby-3.3.0\n"}, "3.3"),
        ({".ruby-version": "2.7.8\n"}, "3.1"),
        ({".tool-versions": "ruby 3.4.1\n"}, "3.4"),
        ({"Gemfile": 'source "https://rubygems.org"\nruby "3.2.2"\n'}, "3.2"),
        ({"Gemfile": 'ruby "~> 3.3.0"\n'}, "3.3"),
        ({"Gemfile": 'ruby ">= 3.1"\n'}, "3.4"),
        ({"Gemfile": "ruby '>= 4.0'\n"}, "4.0"),
        ({"Gemfile": 'gem "rails"\n'}, None),
        ({}, None),
    ],
)
def test_ruby(files: dict[str, str], expected: str | None) -> None:
    assert _version(ruby_version(Texts(files))) == expected


def test_a_version_without_an_image_is_explained() -> None:
    request = ruby_version(Texts({".ruby-version": "2.7.8\n"}))
    assert request is not None and request.note is not None
    assert "Ruby 2.7" in request.note and "3.1" in request.note


@pytest.mark.parametrize(
    ("wanted", "accepted", "refused"),
    [
        ("^8.1", ["8.1", "8.4"], ["8.0", "7.4"]),
        ("^7.4 || ^8.0", ["7.4", "8.0", "8.3"], []),
        ("^7.4|^8.0", ["7.4", "8.3"], []),
        (">=8.1 <8.4", ["8.1", "8.3"], ["8.4", "8.0"]),
        (">=8.1,<8.4", ["8.1", "8.3"], ["8.4"]),
        ("~8.2.0", ["8.2"], ["8.3", "8.1"]),
        ("~8.1", ["8.1", "8.4"], ["8.0"]),
        ("8.2.*", ["8.2"], ["8.3"]),
        ("7.4 - 8.1", ["7.4", "8.1"], ["8.2"]),
        ("~8.1.0 || ~8.3.0", ["8.1", "8.3"], ["8.2", "8.4"]),
    ],
)
def test_php_constraints(wanted: str, accepted: list[str], refused: list[str]) -> None:
    allows = php_allows(wanted)

    def ask(version: str) -> bool:
        return allows(tuple(map(int, version.split("."))))

    assert all(map(ask, accepted)) and not any(map(ask, refused))


@pytest.mark.parametrize(
    ("composer", "expected"),
    [
        ({"require": {"php": "^8.2"}}, "8.4"),
        ({"require": {"php": ">=7.2 <8.0"}}, "7.4"),
        ({"require": {"php": "~8.2.0 || ~8.3.0"}}, "8.3"),
        ({"require": {"php": "^8.2"}, "config": {"platform": {"php": "8.2.15"}}}, "8.2"),
        ({"require": {"monolog/monolog": "^3"}}, None),
    ],
)
def test_php(composer: dict[str, object], expected: str | None) -> None:
    assert _version(php_version(Texts({"composer.json": json.dumps(composer)}))) == expected


@pytest.mark.parametrize(
    ("files", "frameworks", "expected"),
    [
        ({"global.json": '{"sdk": {"version": "8.0.100"}}'}, ["net9.0"], "8"),
        ({}, ["net6.0"], "10"),
        ({}, ["net8.0", "net11.0"], "11"),
        ({}, ["netstandard2.0", "net8.0-windows"], "10"),
        ({}, ["net48"], None),
        ({}, [], None),
    ],
)
def test_dotnet(files: dict[str, str], frameworks: list[str], expected: str | None) -> None:
    assert _version(dotnet_version(Texts(files), frameworks)) == expected


def test_python_from_setup_py() -> None:
    files = Texts({"setup.py": "setup(name='x', python_requires='>=3.8,<3.12')\n"})
    assert _version(python_version(files)) == "3.11"
