"""What will be run, in which environment, and which file said so."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field

Variables = tuple[tuple[str, str], ...]


def variables(values: Mapping[str, str]) -> Variables:
    return tuple(values.items())


@dataclass(frozen=True)
class Step:
    """One command a person would type, and how to judge it."""

    # install, build, test, imports, start or another short word for the screen
    name: str
    command: str
    source: str = ""
    # The same command for Windows, when it differs; used only with --local.
    windows: str = ""
    # Shorter text for the screen.
    shown: str = ""
    # Where to run it, relative to the project.
    folder: str = "."
    env: Variables = ()
    # A more forgiving command, and what it means when only that one works.
    fallback: str = ""
    warning: str = ""
    limit: float | None = None
    # A server never ends by itself: still running at the limit means success.
    stays_up: bool = False
    # A failure is reported but does not decide the verdict.
    advisory: bool = False

    @property
    def text(self) -> str:
        return self.shown or self.command


@dataclass(frozen=True)
class Service:
    """A database or queue the tests talk to, reachable on ``localhost``."""

    name: str
    image: str
    env: Variables = ()
    ports: tuple[int, ...] = ()
    health: str = ""
    source: str = ""


@dataclass
class Part:
    """One thing to check: a folder, the environment it needs and its commands."""

    folder: str
    language: str
    # "Python 3.12", and the tool that installs its packages.
    runtime: str
    manager: str
    image: str
    steps: list[Step] = field(default_factory=list)
    # Before the first step: Debian packages, commands for the administrator, and
    # commands that add tools for the person, such as Poetry.
    packages: list[str] = field(default_factory=list)
    prepare: list[str] = field(default_factory=list)
    tools: list[str] = field(default_factory=list)
    # Plain pip installs into whichever Python runs it, so it gets its own.
    venv: bool = False
    services: list[Service] = field(default_factory=list)
    env: dict[str, str] = field(default_factory=dict)
    # Folders put first on PATH.
    path: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    # Things worth fixing that do not decide the verdict.
    warnings: list[str] = field(default_factory=list)
    source: str = ""
    # Why this part cannot be checked at all.
    refusal: str = ""
    # Tried when this plan fails and nothing explains why.
    alternative: Part | None = None
    # Programs on this computer that --local needs, and the Python that it uses.
    programs: tuple[str, ...] = ()
    interpreter: str = ""

    @property
    def title(self) -> str:
        return " · ".join(text for text in (self.runtime, self.manager) if text)

    def named(self, *names: str) -> list[Step]:
        return [step for step in self.steps if step.name in names]

    @property
    def tested(self) -> bool:
        return any(step.name == "test" for step in self.steps)


@dataclass
class Plan:
    parts: list[Part] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    # Projects in other folders that were seen but are not checked.
    others: list[str] = field(default_factory=list)


def merged(*sources: Mapping[str, str] | Iterable[tuple[str, str]]) -> dict[str, str]:
    result: dict[str, str] = {}
    for source in sources:
        result.update(source)
    return result


__all__ = ["Part", "Plan", "Service", "Step", "Variables", "merged", "variables"]
