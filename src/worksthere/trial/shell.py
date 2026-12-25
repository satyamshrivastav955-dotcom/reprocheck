"""Take a workflow's shell script apart and tell what each command is for."""

from __future__ import annotations

import re
import shlex
from typing import Final

# What a command is for, from least to most telling.
KINDS: Final[tuple[str, ...]] = (
    "skip",
    "other",
    "install",
    "build",
    "test",
    "browser",
    "docker",
)


def units(script: str) -> list[str]:
    """Split a script into complete commands; a loop or an ``if`` stays in one piece."""

    found: list[str] = []
    current: list[str] = []
    # The same lines without the texts that "<<" hands to a command.
    code: list[str] = []
    ending: str | None = None
    for line in script.replace("\r\n", "\n").split("\n"):
        if ending is not None:
            current.append(line)
            if line.strip() == ending:
                ending = None
        else:
            if not current and (not line.strip() or line.lstrip().startswith("#")):
                continue
            current.append(line)
            code.append(line)
            heredoc = re.search(r"<<-?\s*([\"']?)(\w+)\1", line)
            ending = heredoc[2] if heredoc else None
        if ending is None and _complete("\n".join(code)):
            found.append("\n".join(current).strip())
            current, code = [], []
    if current:
        found.append("\n".join(current).strip())
    return [unit for unit in found if unit]


def _bare(text: str) -> str | None:
    """The text without quoted parts and comments; ``None`` when a quote is open."""

    result = re.sub(r"\\\n", " ", text)
    result = re.sub(r"\\.", "_", result)
    result = re.sub(r"\"[^\"]*\"|'[^']*'", "_", result)
    result = re.sub(r"(^|\s)#[^\n]*", r"\1", result)
    return None if '"' in result or "'" in result else result


def _complete(text: str) -> bool:
    if text.endswith("\\") or re.search(r"(?:&&|\|\||\|)\s*$", text):
        return False
    bare = _bare(text)
    if bare is None:
        return False
    words = re.findall(r"(?:^|[;&|\n(]|\b(?:then|do|else)\b)\s*(if|for|while|until|case)\b", bare)
    ends = re.findall(r"(?:^|[;\n&|)]|\s)(fi|done|esac)\b", bare)
    balanced = all(bare.count(a) <= bare.count(b) for a, b in ("{}", "()"))
    return len(words) <= len(ends) and (balanced or "case" in words)


def joined(unit: str) -> str:
    """The unit on one line, for matching and for the screen."""

    return re.sub(r"\s+", " ", re.sub(r"\\\n", " ", unit)).strip()


def without_reports(unit: str) -> str:
    """Maven and Gradle test and then send a report to a website, which needs a key."""

    if not re.search(r"\b(?:mvnw?|gradlew?)\s", unit):
        return unit
    return re.sub(
        r"\s(?:[\w.:-]*\b(?:coveralls|codecov|codacy)[\w-]*:[\w-]+|sonar:sonar|coveralls|sonar(?:qube)?)"
        r"(?=\s|$)",
        "",
        unit,
    )


def pieces(unit: str) -> list[str]:
    """The simple commands of a unit, split at ``&&``, ``||``, ``;`` and pipes."""

    text = joined(unit)
    quoted: list[str] = []

    def hide(match: re.Match[str]) -> str:
        quoted.append(match[0])
        return f"\x00{len(quoted) - 1}\x00"

    text = re.sub(r"\"(?:[^\"\\]|\\.)*\"|'[^']*'", hide, text)
    text = re.sub(r"\b(?:then|do|else|fi|done)\b", ";", text)
    parts = re.split(r"\s*(?:&&|\|\||;|\|)\s*", text)
    restored = [re.sub(r"\x00(\d+)\x00", lambda m: quoted[int(m[1])], part) for part in parts]
    return [part.strip() for part in restored if part.strip()]


# Words in front of a command that do not change what it is for.
_PREFIX: Final = re.compile(
    r"""^(?: (?:bash|sh|source|\.)\s+(?:-\w+\s+)*(?=[\w./]+/|\S+\.sh)
      | [A-Za-z_]\w*=(?:"[^"]*"|'[^']*'|\S*)\s+
      | (?:sudo|time|command|exec|env)\s+(?:-[EHn]+\s+)*
      | (?:xvfb-run|catchsegv)\s+(?:-\S+\s+(?:"[^"]*"\s+)?)*
      | uv\s+run\s+(?:(?:--(?:group|extra|with[\w-]*|python|project|directory|package|env-file
          |index|only-group|no-group|resolution)|-[pw])[ =](?:"[^"]*"|\S+)\s+|-{1,2}[\w-]+\s+)*
      | (?:poetry|pdm|pipenv|rye|hatch|pixi)\s+run\s+(?:--\s+)?
      | (?:bundle\s+exec|corepack|npx(?:\s+(?:--yes|-y|--no-install|--no))?|bunx)\s+
      | (?:pnpm|yarn)\s+(?:exec|dlx)\s+
      | (?:python[\d.]*|py)\s+(?:-[WX]\s*\S+\s+|-[BEIOPSbdsuv]+\s+)*-m\s+
      | coverage\s+run\s+-m\s+
      | coverage\s+run\s+
      | (?:nice|timeout\s+\S+|retry(?:\s+-\S+\s+\S+)*)\s+
      )""",
    re.VERBOSE,
)


def _strip_prefix(command: str) -> str:
    previous = None
    while previous != command:
        previous = command
        command = _PREFIX.sub("", command, count=1)
    return command


_RUNNER: Final = r"(?:npm|yarn|pnpm|bun|composer|deno task)(?: (?:-\S+|--\S+ \S+|workspaces? \S+))*"
_LINT: Final = (
    r"lint\w*|\w*lint|fmt|format\w*|prettier|typecheck|type-check|check-types|types?|tsc|spell\w*|"
    r"docs?|audit|coverage-report|size\w*|bench\w*|knip|publint|license\w*|codegen:check|"
    r"check:(?!all)\S*|stylecheck|cs|cs-fix|phpstan|psalm|pint|style|analy[sz]e"
)
_RULES: Final[tuple[tuple[str, re.Pattern[str]], ...]] = tuple(
    (kind, re.compile(pattern))
    for kind, pattern in (
        ("docker", r"^(?:docker(?:-compose)?|podman|minikube|kind|kubectl|helm|act)\s"),
        (
            "other",
            r"^git (?:config|clone|lfs|submodule)\b|^(?:echo|printf|cat) .*>|^tee (?!/dev/)\S",
        ),
        ("install", r"^(?:make|gmake|just|task|invoke|inv) (?:install|setup|prepare|deps)[-_]\w+$"),
        # Packaging with the tests switched off is a build.
        (
            "build",
            r"^(?:\./)?(?:mvnw?|gradlew?)\b"
            r".*(?:-Dmaven\.test\.skip|-DskipTests|-x test\b)(?!=false)",
        ),
        (
            "browser",
            r"^(?:playwright|cypress|testcafe|nightwatch|wdio|percy|lhci|chromatic)\b"
            rf"|^{_RUNNER} (?:run |-r |--filter \S+ )*\S*(?:e2e|playwright|cypress|browser|"
            r"storybook|visual)\S*",
        ),
        (
            "skip",
            r"^(?:flake8|pylint|black|isort|mypy|pyright|basedpyright|ty|ruff|bandit|codespell|"
            r"pre-commit|prek|pyupgrade|vulture|pydocstyle|interrogate|deptry|"
            r"eslint|prettier|stylelint|tslint|biome|oxlint|tsc --noEmit|attw|publint|"
            r"golangci-lint|staticcheck|gofmt|gofumpt|goimports|govulncheck|gosec|go vet|go fmt|"
            r"cargo (?:\+\S+ )?(?:fmt|clippy|doc|audit|deny|bench|publish|semver-checks|machete|"
            r"hack --version|llvm-cov report)|rustfmt|"
            r"rubocop|brakeman|standardrb|phpstan|psalm|php-cs-fixer|phpcs|pint|rector|"
            r"(?:\./)?vendor/bin/(?:phpstan|psalm|php-cs-fixer|phpcs|pint|rector)|"
            r"shellcheck|shfmt|hadolint|actionlint|zizmor|yamllint|markdownlint\S*|commitlint|"
            r"codecov|coveralls|codacy|sonar\S*|twine|semantic-release|changeset|typos|cspell|"
            r"sphinx-build|mkdocs|typedoc|coverage (?:report|xml|html|combine|json|lcov)|"
            r"dotnet format|dotnet nuget push|mix (?:format|credo|dialyzer|docs)|"
            r"clang-format|clang-tidy|cppcheck|cmake-format|gcovr|lcov|gcov|"
            r"(?:\S*/)(?:lint|fmt|format|docs?|coverage|publish|release|deploy|check)[\w-]*"
            r"(?:\.\w+)?|"
            r"go test .*-fuzz\S*|"
            r"echo|printf|ls|pwd|cat|date|which|whoami|df|free|uname|lscpu|nproc|printenv|env|"
            r"set|true|sleep|exit|return|test|\[|\[\[|wc|head|tail|grep|tee|sort|du|tree|"
            r"git|gh|hub|"
            r"\S+ (?:--version|-V|-v|-version|version))(?=\s|$)"
            rf"|^{_RUNNER} (?:run |run-script |-r |--filter \S+ )*(?:{_LINT})(?=[\s:]|$)"
            r"|^(?:make|just|task) (?:\S+ )*(?:check-)?(?:lint|fmt|format|style|docs?|vet|types?|"
            r"typecheck|coverage-report)(?:-check)?(?=\s|$)|"
            r"^(?:tox|nox) .*\b(?:lint|mypy|docs?|pre-commit|typing|style|flake8|ruff)\b",
        ),
        (
            "test",
            r"^(?:pytest|py\.test|unittest|tox|nox|nose2?|nosetests|green|stestr|trial|behave|"
            r"jest|vitest|mocha|ava|tap|tape|karma|qunit|uvu|jasmine|c8|nyc|node --test|"
            r"go test|gotestsum|ginkgo|"
            r"cargo (?:\+\S+ )?(?:test|nextest|t|llvm-cov|tarpaulin|insta test|"
            r"hack\b.*\btest)|cross test|"
            r"(?:\./)?mvnw?\b.*\b(?:test|verify|package|install|integration-test)\b|"
            r"(?:\./)?gradlew?\b.*\b(?:test\w*|check|build|\w+Test)\b|"
            r"dotnet (?:test|run .*test)|ctest|meson test|ninja\b.*\btest|bazel(?:isk)? test|"
            r"rspec|rake|cucumber|(?:bin/)?rails test|(?:bin/)?rake\b|minitest|"
            r"(?:php (?:-d \S+ )*)?(?:\./)?(?:vendor/bin/)?(?:phpunit|simple-phpunit|pest|"
            r"paratest|codecept|phpspec|behat)|php artisan test|"
            r"mix test|rebar3 (?:eunit|ct|proper)|(?:dart|flutter|swift|deno|bun|zig|lein|sbt|"
            r"stack|cabal|crystal|raco|luarocks|v|nimble|opam|dune) (?:\S+ )*?"
            r"(?:test|spec|runtest)|"
            r"(?:make|gmake|just|task|ninja|invoke|inv|rye|hatch|pixi|moon|nx|turbo|lerna)\b"
            r".*\b(?:tests?|check|check-all|unittest|unit|ci|testall|test[-_]\w+|\w+[-_]tests?|"
            r"test:\S+)(?=\s|$)|"
            r"manage\.py test|(?:python3? )?(?:\./)?(?:manage|runtests|run_tests|setup)\.py"
            r" ?(?:test)?.*\b(?:tests?|runtests)|(?:\./)?\S*(?:run_?tests?|test_all|testsuite)"
            r"(?:\.\w+)?)(?=\s|$)"
            rf"|^{_RUNNER} (?:run |run-script |-r |--filter \S+ )*(?:t|test\S*|\S*:test|unit\S*|"
            r"coverage|jest|vitest|mocha|spec)(?=\s|$)"
            rf"|^{_RUNNER} (?:run|run-script) (?:ci|check|verify)(?=\s|$)"
            r"|^(?:python3? )?(?:\S*/)?(?:run[-_]?)?(?:all[-_]?)?tests?(?:[-_](?:all|ci|suite))?"
            r"(?:\.\w+)?(?=\s|$)",
        ),
        (
            "install",
            r"^(?:pip3?|uv pip) (?:install|sync)|^uv (?:sync|venv|lock|tool install|python)|"
            r"^(?:poetry|pdm|pipenv|rye|pixi|bundle|composer|conan|vcpkg|rebar3|shards|nimble|"
            r"opam|pipx|gem|conda|mamba|micromamba) (?:\S+ )*?(?:install|sync|lock|update|"
            r"config|self|use|get-deps|require|create)|"
            r"^(?:npm|pnpm|yarn|bun) (?:\S+ )*?(?:ci|install|i|add|link|config|set)(?=\s|$)|"
            r"^(?:yarn|pnpm|bun)$|^yarn --\S+|^(?:npm|yarn|pnpm) (?:-g|--global)|^enable$|"
            r"^corepack|^prepare \S+@|^go (?:mod|get|install|work)|"
            r"^cargo (?:\+\S+ )?(?:fetch|install|binstall)|^rustup|"
            r"^dotnet (?:restore|tool|workload)|"
            r"^mix (?:deps\S*|local\S*)|^(?:dart|flutter) pub|^(?:make|just|task) (?:\S+ )*"
            r"(?:deps|install\S*|setup|bootstrap|init|develop|venv|requirements)(?=\s|$)|"
            r"^stack setup|^cabal update|^luarocks install|^apt(?:-get)? |^brew |^choco |"
            r"^add-apt-repository|^virtualenv|^venv |^python3? -m venv|"
            r"^(?:\S*/)(?:install|setup|bootstrap|deps|requirements)[\w-]*(?:\.\w+)?(?=\s|$)|"
            r"^php artisan key:generate|^luarocks",
        ),
        (
            "build",
            r"^(?:go (?:build|generate|run)|cargo (?:\+\S+ )?(?:build|check|b|c|hack|run|xtask)|"
            r"(?:\./)?mvnw?|(?:\./)?gradlew?|dotnet (?:build|publish|pack|msbuild)|msbuild|"
            r"cmake|meson|ninja|make|gmake|just|(?:\./)?configure|autoreconf|(?:\./)?autogen\.sh|"
            r"(?:\./)?bootstrap\S*|\./buildconf|bazel(?:isk)? build|qmake\S*|scons|xmake|"
            r"build|python3? setup\.py|maturin|cibuildwheel|tsc|tsup|rollup|webpack|vite build|"
            r"esbuild|next build|mix (?:compile|ecto\S*|assets\S*|do)|sbt|lein|stack|cabal|"
            r"swift build|dart compile|flutter build|zig build|crystal build|shards build|"
            r"php artisan|(?:bin/)?rails|(?:turbo|nx|lerna|moon)\b|(?:\S*/)build[\w-]*(?:\.\w+)?)"
            r"(?=\s|$)"
            rf"|^{_RUNNER} (?:run |run-script |-r |--filter \S+ )*(?:build|compile|bundle|"
            r"prepare|generate|codegen|dist|pack|prebuild|setup|bootstrap)\S*",
        ),
    )
)


def kind(unit: str) -> str:
    """What a unit is for: the most telling of its simple commands."""

    best = "skip"
    for piece in pieces(unit):
        found = _piece_kind(piece)
        if KINDS.index(found) > KINDS.index(best):
            best = found
    return best


def _piece_kind(piece: str) -> str:
    command = _strip_prefix(piece.strip("(){} "))
    if not command or re.fullmatch(r"[A-Za-z_]\w*=.*", command):
        return "skip" if not command else "other"
    for name, pattern in _RULES:
        if pattern.search(command):
            return name
    return "other"


def words(command: str) -> list[str]:
    try:
        return shlex.split(command, comments=True)
    except ValueError:
        return command.split()


def apt_packages(unit: str) -> list[str] | None:
    """The packages of ``apt-get install`` commands, or ``None`` when there is none."""

    found: list[str] | None = None
    for piece in pieces(unit):
        command = _strip_prefix(piece.strip("(){} "))
        match = re.match(r"(?:apt|apt-get|aptitude)\s+(.*)$", command)
        if match is None:
            continue
        found = [] if found is None else found
        arguments = words(match[1])
        if "install" not in arguments and "build-dep" not in arguments:
            continue
        skip = False
        for argument in arguments:
            if skip:
                skip = False
            elif argument in {"-o", "-t", "--target-release"}:
                skip = True
            elif argument.startswith(("-", "./", "/")) or argument in {"install", "build-dep"}:
                continue
            elif match := re.fullmatch(r"([a-z0-9][a-z0-9.+-]*)(?::\w+)?(?:=\S+)?", argument):
                found.append(match[1])
    return found


__all__ = ["KINDS", "apt_packages", "joined", "kind", "pieces", "units", "words"]
