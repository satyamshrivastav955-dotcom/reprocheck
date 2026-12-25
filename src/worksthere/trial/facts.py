"""What the project's own files say about a name, a path or a setting."""

from __future__ import annotations

import posixpath
import re
from collections.abc import Iterable
from dataclasses import dataclass
from functools import cached_property
from pathlib import Path
from typing import Any, Final

from .envfile import read_env
from .plan import Service, variables
from .system import SERVICES, known_service
from .tree import Folder, FolderTree, Tree

# Texts for people, and scripts that set a computer up.  A list of packages is neither.
_DOCUMENTS: Final = re.compile(
    r"^(?!requirements[^/]*\.(?:txt|in)$)(?:readme|install|installation|contributing|development|"
    r"developing|hacking|setup|usage|getting[-_]?started|building|build|quickstart|bootstrap|"
    r"requirements)\b[^/]*(?<!\.py)(?<!\.cfg)(?<!\.rs)(?<!\.xml)(?<!\.gradle)(?<!\.kts)$|"
    r"^(?:\.github|docs?|documentation|wiki)/[^/]*(?:readme|install|contribut|develop|setup|"
    r"getting|build|quick|start|usage|config|environment)[^/]*\.(?:md|rst|txt|adoc|mdx)$|"
    r"^(?:\.devcontainer/)?(?:Dockerfile[^/]*|Aptfile|apt\.txt|packages\.txt|Brewfile|"
    r"shell\.nix|flake\.nix|Vagrantfile)$|^(?:scripts?|tools|bin)/[^/]*(?:setup|install|bootstrap)"
    r"[^/]*\.(?:sh|bash)$",
    re.IGNORECASE,
)
_ENV_EXAMPLES: Final[tuple[str, ...]] = (
    ".env.example",
    ".env.sample",
    ".env.template",
    ".env.dist",
    ".env.default",
    ".env.defaults",
    ".env.local.example",
    ".env.development.example",
    "env.example",
    "example.env",
    "sample.env",
    ".example.env",
)
_COMPOSE: Final[tuple[str, ...]] = (
    "docker-compose.yml",
    "docker-compose.yaml",
    "compose.yml",
    "compose.yaml",
    "docker-compose.dev.yml",
    "docker-compose.test.yml",
    "docker/docker-compose.yml",
    ".devcontainer/docker-compose.yml",
)


_RECIPES: Final = re.compile(
    r"^(?:[\w.-]+/){0,3}(?:readme[^/]*\.(?:md|rst|txt)|makefile|justfile|dockerfile[^/]*|"
    r"(?:setup|install|bootstrap|build|run)[\w-]*\.sh)$",
    re.IGNORECASE,
)
_SAME_AS: Final = re.compile(
    r"\b(?:environment|dependenc(?:y|ies)|requirements?|installation|packages)\b[^\n.]{0,60}"
    r"\b(?:same as|identical to|same with|"
    r"(?:follow|refer to|see|from|based on|according to)\b[^\n]{0,60}\]\(https?://github\.com/)"
    r"|\b(?:follow|refer to|see)\b[^\n]{0,40}\]\(https?://github\.com/[^\n]{0,120}"
    r"\b(?:environment|installation|install|dependenc(?:y|ies)|requirements|set ?up)\b",
    re.IGNORECASE,
)
# From a heading such as "## Dependencies" to the next heading.
_NEEDS: Final = re.compile(
    r"^#{1,6}[^\n]*(?:dependenc|requirement|prerequisite|what you need)[^\n]*\n"
    r"((?:(?!#{1,6} )[^\n]*\n?)+)",
    re.IGNORECASE | re.MULTILINE,
)
_WINDOWS: Final = re.compile(
    r"\bWindows\b|\bWin(?:32|64|10|11)\b|\bVisual Studio\b(?! Code)|\bMSVC\b|\bMinGW\b|"
    r"\w\.(?:exe|dll|bat)\b"
)
_OTHER_SYSTEM: Final = re.compile(
    r"\b(?:Linux|Ubuntu|Debian|Fedora|Arch|mac ?OS|Mac OS X|OS ?X|Homebrew|brew|apt|apt-get|Unix|"
    r"platforms)\b",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class Rule:
    """The ``.gitignore`` line that keeps a file out of git."""

    file: str
    line: int
    pattern: str


@dataclass(frozen=True)
class Absent:
    """Why something the project uses is not there for somebody else."""

    # left out, ignored, case, submodule or outside
    reason: str
    path: str
    # For "case": how the file is really spelled.  For "submodule": its folder.
    actual: str = ""
    rule: Rule | None = None


_RUNS_COMMANDS: Final = re.compile(
    r"^(?:[\w-]+/)?(?:GNUmakefile|[Mm]akefile|[Tt]askfile\.(?:dist\.)?ya?ml|\.?[Jj]ustfile|\.?mise\.toml|"
    r"(?:docker-)?compose(?:\.[\w-]+)?\.ya?ml)$"
)


class Facts:
    """Lookups in one project, made only when a failure needs them."""

    def __init__(self, tree: Tree, folder: str = ".") -> None:
        self.tree = tree
        self.folder = folder
        self.here = Folder(tree, folder)

    # --- documents -------------------------------------------------------------------

    @cached_property
    def documents(self) -> dict[str, str]:
        """The texts that tell a newcomer how to set the project up."""

        found: dict[str, str] = {}
        prefix = "" if self.folder == "." else self.folder + "/"
        for path in self.tree.entries:
            inner = path[len(prefix) :] if path.startswith(prefix) else path
            if _DOCUMENTS.match(inner) or _DOCUMENTS.match(path):
                text = self.tree.text(path)
                if text:
                    found[path] = text
            if len(found) >= 40:
                break
        return found

    @cached_property
    def recipes(self) -> dict[str, str]:
        """Documents, and other files whose commands install something."""

        found = dict(self.documents)
        for path in self.tree.entries:
            if len(found) >= 60:
                break
            if _RECIPES.search(path) and path not in found and (text := self.tree.text(path)):
                found[path] = text
        # A book or a course explains the installation in one of its chapters.
        chapters = [path for path in self.tree.entries if re.search(r"\.(?:md|rst)$", path, re.I)]
        for path in chapters[:200]:
            if len(found) >= 80:
                break
            text = "" if path in found else self.tree.text(path) or ""
            if re.search(r"\b(?:pip3?|conda|mamba) install\b", text):
                found[path] = text
        return found

    def disowned(self, name: str) -> str | None:
        """The document that tells people not to install from this file."""

        pattern = re.compile(
            rf"{re.escape(posixpath.basename(name))}[\s\S]{{0,250}}?"
            r"\b(?:don['\u2019]?t|do not|not to)\b\W{0,4}"
            r"(?:configure|install|use|create|set ?up)\b",
            re.IGNORECASE,
        )
        return next((path for path, text in self.documents.items() if pattern.search(text)), None)

    @cached_property
    def comfy_nodes(self) -> bool:
        """Whether this is an add-on for ComfyUI, which people use without building it."""

        return "NODE_CLASS_MAPPINGS" in (self.tree.text("__init__.py") or "")

    @cached_property
    def environment_elsewhere(self) -> str | None:
        """The document that sends people to another project for the environment."""

        return next((path for path, text in self.documents.items() if _SAME_AS.search(text)), None)

    @cached_property
    def docker_environment(self) -> str | None:
        """The Dockerfile of this folder, when the documents tell people to use Docker."""

        file = self.here.first("Dockerfile", "docker/Dockerfile")
        told = any(
            re.search(r"\bdocker[- ](?:compose|build|run)\b", text, re.IGNORECASE)
            for path, text in self.documents.items()
            if "ockerfile" not in path
        )
        return self.here.full(file) if file and told else None

    @cached_property
    def for_colab(self) -> bool:
        """Whether the project opens its notebooks in Google Colab."""

        books = [path for path in self.tree.entries if path.endswith(".ipynb")]
        texts = [*self.documents.values(), *(self.tree.text(path) or "" for path in books[:4])]
        if books and all(re.search(r"(?:^|[/_-])colab\b", path, re.I) for path in books):
            return True
        return bool(books) and any("colab.research.google.com/" in text for text in texts)

    def documented(self, *names: str) -> str | None:
        """The document that mentions one of the names as a word."""

        words = [re.escape(name) for name in names if name]
        if not words:
            return None
        pattern = re.compile(rf"(?<![\w-])(?:{'|'.join(words)})(?![\w-])", re.IGNORECASE)
        return next((path for path, text in self.documents.items() if pattern.search(text)), None)

    def listed_as_need(self, name: str) -> str | None:
        """The document with a section about what people need that mentions the name."""

        word = re.compile(rf"(?<![\w-]){re.escape(name)}(?![\w-])", re.IGNORECASE)
        for path, text in self.documents.items():
            if any(word.search(section) for section in _NEEDS.findall(text)):
                return path
        return None

    @cached_property
    def windows_only(self) -> str | None:
        """The file that shows that the project is for Windows and for nothing else."""

        texts = list(self.documents.items())
        if any(_OTHER_SYSTEM.search(text) for _, text in texts):
            return None
        said = next((path for path, text in texts if _WINDOWS.search(text)), None)
        return said or next((path for path in self.tree.entries if path.endswith(".vcxproj")), None)

    @cached_property
    def env_example(self) -> str | None:
        """The template a newcomer copies to ``.env``, relative to the folder."""

        return self.here.first(*_ENV_EXAMPLES)

    @cached_property
    def example_variables(self) -> dict[str, str]:
        text = self.here.text(self.env_example) if self.env_example else None
        return read_env(text or "")

    def variable_documented(self, name: str) -> str | None:
        if name in self.example_variables:
            return self.here.full(self.env_example or "")
        return self.documented(name) or self._set_by(name)

    def _set_by(self, name: str) -> str | None:
        """The file with the project's own commands that gives a variable its value."""

        given = re.compile(
            rf"^[\s-]*(?:export\s+|\w+\s+-e\s+)?{re.escape(name)}\s*[:?]?[:=]", re.MULTILINE
        )
        for path in self.tree.entries:
            if _RUNS_COMMANDS.search(path) and given.search(self.tree.text(path) or ""):
                return path
        return None

    # --- services --------------------------------------------------------------------

    @cached_property
    def compose_services(self) -> dict[str, tuple[str, Service]]:
        """Services of the compose file: its own name -> (known name, service)."""

        found: dict[str, tuple[str, Service]] = {}
        for folder in {self.folder, "."}:
            here = Folder(self.tree, folder)
            for name in _COMPOSE:
                data = here.yaml(name) if here.first(name) else None
                table = data.get("services") if isinstance(data, dict) else None
                for own, item in table.items() if isinstance(table, dict) else ():
                    if isinstance(item, dict):
                        service = _compose_service(own, item, here.full(name))
                        if service is not None:
                            found.setdefault(own, service)
        return found

    def service(self, name: str) -> tuple[Service, str | None]:
        """How to start a known service, and the file that says it is needed."""

        for own, (known, service) in self.compose_services.items():
            if known == name or own == name:
                return service, service.source
        service = SERVICES[name]
        return service, self.documented(name, service.name)

    # --- paths -----------------------------------------------------------------------

    @cached_property
    def _by_lower(self) -> dict[str, str]:
        names = {path.lower(): path for path in self.tree.folders}
        names.update({path.lower(): path for path in self.tree.entries})
        return names

    def spelled(self, path: str) -> str | None:
        """The path as it exists with other letter case, when it does."""

        if self.tree.has(path):
            return None
        return self._by_lower.get(path.lower())

    def other_case(self, candidates: Iterable[str]) -> Absent | None:
        """The candidate that is there with other capital letters, when none fits exactly."""

        paths = [posixpath.normpath(path) for path in candidates if path]
        if any(self.tree.has(path) for path in paths):
            return None
        for path in paths:
            actual = self._by_lower.get(path.lower())
            if actual is not None:
                return Absent("case", path, actual)
        return None

    def left_out(self, path: str) -> str | None:
        """The file or folder on this computer that git does not track."""

        for item in self.tree.left_out:
            if item == path or (item.endswith("/") and (path + "/").startswith(item)):
                return item
        return None

    def absent(self, candidates: Iterable[str]) -> Absent | None:
        """Explain why none of the candidate paths is in the project."""

        paths = [path for path in dict.fromkeys(map(posixpath.normpath, candidates)) if path]
        inside = [path for path in paths if not path.startswith(("../", "/"))]
        if any(self.tree.has(path) for path in inside):
            return None
        for path in inside:
            item = self.left_out(path)
            if item is not None and self._exists(path):
                return Absent("left out", path, item, self.ignored(path))
        for path in inside:
            actual = self.spelled(path)
            if actual is not None:
                return Absent("case", path, actual)
        for path in inside:
            for module in self.tree.absent_submodules:
                if path == module or path.startswith(module + "/"):
                    return Absent("submodule", path, module)
        for path in inside:
            rule = self.ignored(path)
            if rule is not None:
                return Absent("ignored", path, rule=rule)
        for path in paths:
            if path.startswith("../"):
                return Absent("outside", path)
        return None

    def _exists(self, path: str) -> bool:
        root = getattr(self.tree, "root", None)
        return not isinstance(root, Path) or (root / path).exists()

    def ignored(self, path: str) -> Rule | None:
        """The ignore rule that matches a path, or ``None``."""

        import tempfile

        from .gitcopy import GitError, run_git

        if isinstance(self.tree, FolderTree):
            if self.tree.kind != "git":
                return None
            return _check_ignore(self.tree.root, path)
        rules = [name for name in self.tree.entries if posixpath.basename(name) == ".gitignore"]
        if not rules:
            return None
        with tempfile.TemporaryDirectory(prefix="worksthere-rules-") as folder:
            root = Path(folder)
            try:
                run_git("init", "--quiet", "--template=", str(root))
            except GitError:
                return None
            for name in rules[:200]:
                target = root / name
                if ".." in Path(name).parts:
                    continue
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(self.tree.text(name) or "", encoding="utf-8")
            return _check_ignore(root, path)

    # --- files used as data ----------------------------------------------------------

    @cached_property
    def large_file_pointers(self) -> list[str]:
        """Files that hold only a Git LFS pointer instead of their content."""

        rules = [name for name in self.tree.entries if posixpath.basename(name) == ".gitattributes"]
        if not any("filter=lfs" in (self.tree.text(name) or "") for name in rules):
            return []
        found = []
        for path, entry in self.tree.entries.items():
            if entry.link is None and 100 < entry.size < 200:
                text = self.tree.text(path) or ""
                if text.startswith("version https://git-lfs.github.com/spec/"):
                    found.append(path)
        return found


def _check_ignore(root: Path, path: str) -> Rule | None:
    from .gitcopy import GitError, run_git

    try:
        output = run_git("-C", str(root), "check-ignore", "-v", "--no-index", "--", path)
    except GitError:
        return None
    match = re.match(r"(.*?):(\d+):(.*?)\t", output.decode("utf-8", "replace"))
    if match is None or match[3].startswith("!"):
        return None
    # An absolute path is this person's own global ignore file.
    own = Path(match[1]).is_absolute() or match[1].startswith("~")
    return Rule("" if own else match[1], int(match[2]), match[3])


def _compose_service(own: str, item: dict[str, Any], source: str) -> tuple[str, Service] | None:
    image = item.get("image")
    if not isinstance(image, str):
        return None
    image = re.sub(r"\$\{\w+(?::?-([^}]*))?\}", lambda m: m[1] or "", image).rstrip(":")
    known = known_service(image) or known_service(own)
    if known is None or "$" in image:
        return None
    env = item.get("environment")
    pairs: list[tuple[str, str]] = []
    if isinstance(env, dict):
        pairs = [(str(name), str(value or "")) for name, value in env.items()]
    elif isinstance(env, list):
        pairs = [(text.partition("=")[0], text.partition("=")[2]) for text in map(str, env)]
    values = {}
    for name, value in pairs:
        text = re.sub(r"\$\{\w+(?::?-([^}]*))?\}", lambda m: m[1] or "", value)
        values[name] = text or "postgres"
    usual = SERVICES[known]
    if known in {"postgres", "mysql", "mariadb"} and not any("PASSWORD" in name for name in values):
        values.update(dict(usual.env))
    health = usual.health
    return known, Service(usual.name, image, variables(values), usual.ports, health, source)


__all__ = ["Absent", "Facts", "Rule"]
