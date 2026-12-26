"""Explain a failure from what the command printed and what the project's files say.

Every rule needs evidence from both sides or an unmistakable message.  When no rule
fits, there is no guess: :func:`essence` returns the real error lines instead.
"""

from __future__ import annotations

import ast
import posixpath
import re
import shlex
import sys
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field, replace
from functools import cached_property
from typing import Final

from . import notebooks
from .counts import Counts
from .facts import Absent, Facts
from .languages.base import HOME
from .missing import Miss, candidates, misses, place, relative
from .plan import Part, Service, Step
from .pyimports import Imports, root_of, scan
from .rooms import Outcome


@dataclass(frozen=True)
class Repair:
    """A change to the copy in the clean room, to see whether the project works then."""

    # packages, run, admin, project, files, service, screen, version, python-for, install or
    # variable
    kind: str
    values: tuple[str, ...] = ()
    service: Service | None = None


# Suggested commands that "worksthere fix" may start, always without a shell.
COMMANDS: Final = re.compile(
    r"^(?:git (?:add|update-index)|(?:npm|pnpm|yarn|bun) (?:install|add|i)|uv (?:add|lock)|"
    r"poetry (?:add|lock)|pdm (?:add|lock)|pipenv (?:install|lock)|cargo (?:add|update)|"
    r"go mod tidy|bundle (?:add|install|lock)|composer (?:require|update)|dotnet add|"
    r"chmod \+x)(?: |$)"
)
ECHO: Final = re.compile(r"^echo (?P<text>\"[^\"]*\"|'[^']*'|[^>]*?) (?P<how>>>?) (?P<file>\S+)$")


@dataclass(frozen=True)
class Edit:
    """A change to the person's own files that ``worksthere fix`` can make."""

    # append a line, replace text in a line, delete a line, or write a small file
    action: str
    file: str
    text: str = ""
    line: int = 0
    old: str = ""


@dataclass(frozen=True)
class Cause:
    """One reason why a step failed."""

    id: str
    headline: str
    # project: others will see this too.  room: only this check has the problem.
    # known: the project's documents tell people about it.
    fault: str = "project"
    details: tuple[str, ...] = ()
    # Commands or short instructions.
    fix: tuple[str, ...] = ()
    where: str = ""
    # What exactly is missing, for programs that read the result.
    subject: str = ""
    repairs: tuple[Repair, ...] = ()
    # The fix in a form that a program can apply, when it is not a command.
    edits: tuple[Edit, ...] = ()

    @property
    def key(self) -> tuple[str, str]:
        return self.id, self.subject or self.headline

    @property
    def automatic(self) -> bool:
        """Whether ``worksthere fix`` can make at least a part of the change."""

        return bool(self.edits) or any(COMMANDS.match(x) or ECHO.match(x) for x in self.fix)


@dataclass
class Evidence:
    """One failed step and everything that may explain it."""

    facts: Facts
    part: Part
    step: Step
    outcome: Outcome
    # The project's folder in the room.
    project: str
    counts: Counts | None = None
    local: bool = False
    # Keys of the causes that were already repaired.
    known: set[tuple[str, str]] = field(default_factory=set)
    # Packages that this check added, and names for which PyPI has no package.
    added: frozenset[str] = frozenset()
    unknown: frozenset[str] = frozenset()

    @cached_property
    def output(self) -> str:
        if self.notebook:
            report = notebooks.cell_report(self.outcome.output, HOME)
            if report is not None:
                return report
        return without_marks(self.outcome.output)

    @cached_property
    def misses(self) -> list[Miss]:
        return misses(self.output, self.project)

    # --- notebooks

    @cached_property
    def notebook(self) -> str:
        """The notebook that this step runs, or nothing."""

        return self.facts.here.full(self.step.source) if self.step.name == "notebook" else ""

    @cached_property
    def cells(self) -> tuple[str, ...]:
        found = self.facts.tree.notebook(self.notebook) if self.notebook else None
        return found.cells if found is not None else ()

    @cached_property
    def stop(self) -> notebooks.Stop | None:
        return notebooks.stop(self.outcome.output, self.cells) if self.notebook else None

    @cached_property
    def partly(self) -> bool:
        """Most tests ran and passed, so a single message explains little."""

        counts = self.counts
        return counts is not None and counts.passed > 0 and counts.failed > 0

    # --- places

    def at(self, position: int) -> str:
        """The line or the cell that an error message at this position is about."""

        tree, text = self.facts.tree, self.output
        if not self.notebook:
            found = place(text, position, tree, self.project)
            return tree.spot(*found) if found else self._import_line(position)
        before = list(notebooks.CELL.finditer(text, 0, position))
        if not before:
            return self.notebook
        cell = before[-1]
        # The cell may have called a file of the project.
        found = place(text[cell.end() : position], position, tree, self.project)
        return tree.spot(*found) if found else f"{self.notebook} cell [{cell['number']}]"

    def _import_line(self, position: int) -> str:
        """The project's own line that the check of the imports was running."""

        if self.step.name != "imports":
            return ""
        lines = re.findall(
            r"^>>> (?:from (\S+) )?import (.+)$", self.output[:position], re.MULTILINE
        )
        if not lines:
            return ""
        module, names = lines[-1]
        # Of several names, the error says which one is missing.
        said = re.match(r"\S*ImportError: cannot import name '(\w+)'", self.output[position:])
        named = names.split(", ")
        name = said[1] if said and said[1] in named else named[0]
        use = self.imports.use(module, name) if module else self.imports.use(names)
        return self.facts.tree.spot(self.facts.here.full(use.file), use.line) if use else ""

    def where(self, miss: Miss) -> str:
        found = self.at(miss.position)
        if miss.user and miss.user in self.facts.tree.entries:
            if not miss.line and found.startswith(f"{miss.user}:"):
                return found
            return self.facts.tree.spot(miss.user, miss.line) if miss.line else miss.user
        if found or miss.kind not in {"python", "python-name"}:
            return found
        # The check of the import lines names a module, but not who imports it.
        name = root_of(miss.name)
        uses = self.imports.outside
        use = uses.get(name) or next((uses[n] for n in uses if n.startswith(f"{name}.")), None)
        if use is None:
            return ""
        return self.facts.tree.spot(self.facts.here.full(use.file), use.line)

    def candidates(self, miss: Miss) -> list[str]:
        """Where in the project the missing thing would be."""

        if self.notebook and not miss.user:
            # A notebook runs in its own folder.
            miss = replace(miss, user=self.notebook)
        return candidates(miss, self.part.folder, self.project)

    @cached_property
    def imports(self) -> Imports:
        here = self.facts.here
        books = {path: self.facts.tree.notebook(here.full(path)) for path in here.match("*.ipynb")}
        # The notebooks that are run come first, so they are the ones that a message names.
        planned = {step.source for step in self.part.steps if step.name == "notebook"}
        paths = [path for path, book in books.items() if book and book.python]
        return scan(here, sorted(paths, key=lambda path: path not in planned))

    def manifest(self, *names: str) -> str:
        """The project's file that lists dependencies."""

        found = self.facts.here.first(*names)
        return self.facts.here.full(found) if found else names[-1]


def without_marks(output: str) -> str:
    """Node's test report puts ``# `` before everything that a test file prints."""

    if not re.search(r"^# Subtest: ", output, re.MULTILINE):
        return output
    return re.sub(r"^# ", "", output, flags=re.MULTILINE)


Rule = Callable[[Evidence], Cause | None]


def _starts(text: str, *patterns: str) -> re.Match[str] | None:
    return re.search("|".join(patterns), text, re.MULTILINE)


def _sentence(where: str, rest: str, otherwise: str) -> str:
    """``app.py:1 imports helper`` or, without a place, ``It imports helper``."""

    return f"{where} {rest}" if where else otherwise


# --- the room's own limits -------------------------------------------------------------


def _room(kind: str, headline: str, *details: str, repairs: tuple[Repair, ...] = ()) -> Cause:
    return Cause(kind, headline, "room", tuple(details), subject=kind, repairs=repairs)


def _memory(e: Evidence) -> Cause | None:
    if e.outcome.out_of_memory or _starts(
        e.output,
        r"JavaScript heap out of memory",
        r"java\.lang\.OutOfMemoryError",
        r"^c\+\+: fatal error: Killed signal",
        r"\(signal: 9, SIGKILL: kill\)",
        r"DeadKernelError: Kernel died",
    ):
        return _room(
            "memory",
            "It ran out of memory here.",
            "Give Docker or Podman more memory, or try it on a larger computer.",
        )
    return None


def _disk(e: Evidence) -> Cause | None:
    if _starts(e.output, r"No space left on device", r"\bENOSPC\b", r"Disk quota exceeded"):
        return _room("disk", "The disk is full.", "worksthere clean removes what this tool stored.")
    return None


def _time(e: Evidence) -> Cause | None:
    if not e.outcome.timed_out:
        return None
    minutes = max(1, round(e.outcome.seconds / 60))
    word = "minute" if minutes == 1 else "minutes"
    return _room(
        "timeout",
        f"It was still running after {minutes} {word}, so it was stopped.",
        "Allow more time with --timeout, in seconds.",
    )


def _docker(e: Evidence) -> Cause | None:
    if _starts(
        e.output,
        r"Cannot connect to the Docker daemon",
        r"Could not find a valid Docker environment",
        r"\bdocker(?:-compose)?: (?:command )?not found",
        r"docker\.sock\b.*(?:no such file|connect)",
        r"spawn docker ENOENT",
        r"exec: \"docker\": executable file not found",
        r"No such file or directory: 'docker'",
        r"DockerException",
        r"Could not find a working container runtime",
    ):
        return _room(
            "docker",
            "It starts Docker containers, which is not possible inside the clean room.",
        )
    return None


def _playwright(e: Evidence) -> Cause | None:
    """Playwright brings its own browsers, with a command that it prints itself."""

    found = re.findall(r"ms-playwright/(chromium|firefox|webkit|chrome|msedge)", e.output)
    if not found and not re.search(r"\bplaywright install\b", e.output):
        return None
    names = " ".join(sorted({"chromium", *found} if not found else set(found)))
    runner = re.match(r"(?:uv|poetry|pdm|pipenv) run ", e.step.command)
    python = e.part.language == "python"
    command = f"{runner[0] if runner else ''}python -m playwright" if python else "npx playwright"
    repairs = (
        Repair("admin", (f"{command} install-deps {names}",)),
        Repair("run", (f"{command} install {names}",)),
    )
    said = f"{'python -m playwright' if python else 'npx playwright'} install"
    return Cause(
        "browser",
        f"It needs the browsers of Playwright, which come with: {said}",
        "known",
        subject="playwright",
        repairs=() if e.local else repairs,
    )


def _browser(e: Evidence) -> Cause | None:
    if _starts(
        e.output,
        r"Executable doesn't exist at .*chrom",
        r"Cypress (?:binary|verification)",
        r"No binary for Chrome",
        r"(?:Cannot start|Could not find) (?:Chrome|browser|expected browser)",
        r"please set env variable CHROME_BIN",
        r"\b(?:chromedriver|geckodriver)\b.*(?:needs to be|not found|PATH)",
        r"Unable to obtain driver",
        r"NoSuchDriverException",
        r"Failed to launch the browser process",
        r"Browser was not found at the configured",
    ):
        return _room("browser", "It needs a web browser, which the clean room does not have.")
    return None


def _screen(e: Evidence) -> Cause | None:
    if _starts(
        e.output,
        r"no display name and no \$DISPLAY",
        r"[Cc](?:annot|ould not) (?:open|connect to) display",
        r"[Uu]nable to open display",
        r"No available video device",
        r"could not load the Qt platform plugin",
        r"NoSuchDisplayException",
        r"Missing X server or \$DISPLAY",
        r"HeadlessException",
        r"X11: The DISPLAY environment variable is missing",
        r"[Ff]ailed to open (?:the )?(?:X )?display",
        r"Can't connect to X11 window server",
        r"Display\w*Error.*DISPLAY",
        r"KeyError: 'DISPLAY'",
        r"failed to acquire X connection|Bad display name",
        r"Unable to find any valuable Window provider",
        r"[Ff]ailed to initialize GTK|Gtk couldn't be initialized|gtk_init_check\(\) failed",
    ):
        repairs = () if e.local else (Repair("screen", ("xvfb", "xauth")),)
        return _room(
            "display",
            "It opens a window, and the clean room has no screen.",
            repairs=repairs,
        )
    return None


_DEVICES: Final[dict[str, tuple[str, ...]]] = {
    "a Raspberry Pi": (
        r"can only be run on a Raspberry Pi",
        r"Cannot determine SOC peripheral base address",
        r"gpiozero\.exc\.BadPinFactory",
        r"Couldn't detect .*\bboard\b|board not supported",
    ),
    "a camera": (r"can't open camera", r"Camera index out of range", r"Cannot open camera"),
    "a microphone or a speaker": (
        r"No Default (?:Input|Output) Device Available",
        r"PortAudioError: Error querying device",
        r"PyAudio\S* .*Invalid (?:input|output) device",
    ),
    "a device on a serial port": (r"could not open port .*/dev/tty",),
}


def _hardware(e: Evidence) -> Cause | None:
    if _starts(
        e.output,
        r"Torch not compiled with CUDA",
        r"No CUDA GPUs are available",
        r"Found no NVIDIA driver",
        r"CUDA_HOME environment variable is not set",
        r"nvcc: (?:command )?not found",
        r"Attempting to deserialize object on a CUDA device",
    ):
        return _room("gpu", "It needs an NVIDIA graphics card.")
    for device, patterns in _DEVICES.items():
        if _starts(e.output, *patterns):
            return _room("device", f"It needs {device}, which the clean room does not have.")
    if _starts(e.output, r"SDK location not found", r"ANDROID_(?:HOME|SDK_ROOT)"):
        return _room("android", "It needs the Android SDK, which is not available here.")
    return None


def _apple(e: Evidence) -> Cause | None:
    """Apple's MLX comes without its main part when it is installed on Linux."""

    if not _starts(e.output, r"\S*ImportError: libmlx\.so: cannot open shared object file"):
        return None
    from .packages import python_repair

    return _room(
        "apple",
        "It uses MLX, which is made for Macs. On Linux, MLX needs the package mlx-cpu too.",
        repairs=python_repair(e, "mlx[cpu]"),
    )


def _visual_studio(e: Evidence) -> Cause | None:
    if e.part.manager == "Visual Studio":
        # Only a file that is not in git stops people with Visual Studio as well.
        absent = _missing_file(e)
        if absent is not None and absent.id == "not-committed":
            return absent
        return _room(
            "visual-studio",
            "It is made for Visual Studio, and the compiler of the clean room cannot build it.",
        )
    if _starts(
        e.output,
        r"error MSB4278:",
        r"error MSB(?:4019|3644|3086|4216|8020):.*(?:Visual ?Studio|\.NETFramework|Microsoft\.Cpp|"
        r"WebApplication|AL\.exe)",
        r"error NETSDK1100:",
        r"The imported project .*(?:VisualStudio|WindowsXaml|Microsoft\.Cpp)",
    ):
        return _room(
            "visual-studio", "It needs Visual Studio on Windows, and the clean room runs Linux."
        )
    return None


_TOO_OLD: Final[tuple[str, ...]] = (
    r"Requested '(?P<what>[\w.+-]+) (?P<want>[^'\n]+)' but version of \S+ is (?P<have>[\w.]+)",
    r"Dependency (?P<what>\S+) found: NO\W+found '?(?P<have>[\w.]+)'? but need: "
    r"'(?P<want>[^'\n]+)'",
    r"(?P<what>Meson) version is (?P<have>\S+) but project requires (?P<want>[^\n]+)",
    r"(?P<what>CMake) (?P<want>[\d.]+) or higher is required\.\s+You are running version "
    r"(?P<have>[\d.]+)",
    r"Package dependency requirement '(?P<what>\S+) (?P<want>[^'\n]+)' could not be satisfied\.\s+"
    r"Package '\S+' has version '(?P<have>[^'\n]+)'",
)


def _older_here(e: Evidence) -> Cause | None:
    """A system package is there, in a version that the project does not take."""

    for pattern in _TOO_OLD:
        match = re.search(pattern, e.output)
        if match:
            here = f"The clean room has {match['what']} {match['have']}"
            want = match["want"].strip().rstrip(".")
            return _room("room-version", f"{here}, and the project needs {want}.")
    # A library that was just installed for the project, without a newer part of it.
    for match in re.finditer(
        r"error: (?:unknown type name|use of undeclared identifier|"
        r"[‘'](?=\w+[’'] (?:undeclared|was not declared))) ?[‘']?(\w+)",
        e.output,
    ):
        for kind, package in e.known:
            plain = re.sub(r"^lib|-dev$|[\d.-]+(?=-dev$)", "", package)
            if kind != "system-package" or len(plain) < 3 or "-dev" not in package:
                continue
            if match[1].lower().startswith(plain.lower()):
                return _room(
                    "room-version",
                    f"The clean room's {package.removesuffix('-dev')} is too old for the project: "
                    f"it has no {match[1]}.",
                )
    return None


def _compiler_words(e: Evidence) -> Cause | None:
    """Tests that compare the messages of the Rust compiler, which every version words anew."""

    match = re.search(r"/trybuild-[\d.]+/src/run\.rs:[\d:]+\n(\d+) of (\d+) tests failed", e.output)
    if match is None or "ACTUAL OUTPUT:" not in e.output:
        return None
    return Cause(
        "compiler-messages",
        f"{match[1]} of {match[2]} tests expect other words from the Rust compiler than "
        f"{e.part.runtime} uses.",
        details=("The compiler changes its messages in new versions. The library may be fine.",),
        fix=(
            "Store the new messages with: TRYBUILD=overwrite cargo test",
            "Or run these tests with one fixed version of Rust.",
        ),
        subject="trybuild",
    )


# (who, what a library says without a login, how documents speak about it)
_LOGINS: Final[tuple[tuple[str, str, tuple[str, ...]], ...]] = (
    (
        "Google Cloud",
        r"DefaultCredentialsError|Could not automatically determine credentials|"
        r"Could not load the default credentials",
        ("gcloud", "Google Cloud", "Vertex AI", "GOOGLE_APPLICATION_CREDENTIALS"),
    ),
    (
        "Amazon Web Services",
        r"NoCredentialsError|Unable to locate credentials|CredentialsProviderError|"
        r"Could not load credentials from any providers|\bRegion is missing\b|NoRegionError",
        ("AWS", "AWS_ACCESS_KEY_ID", "Amazon Web Services"),
    ),
    ("Azure", r"DefaultAzureCredential failed|Please run 'az login'", ("Azure", "az login")),
    (
        "Kaggle",
        r"Could not find kaggle\.json|Missing username in configuration",
        ("kaggle.json", "KAGGLE_USERNAME", "Kaggle"),
    ),
    (
        "Hugging Face",
        r"GatedRepoError|LocalTokenNotFoundError|You are trying to access a gated repo",
        ("huggingface-cli", "hf auth", "HF_TOKEN", "HUGGINGFACE_TOKEN", "access token"),
    ),
    (
        "Weights & Biases",
        r"api_key not configured \(no-tty\)|No API key configured\. Use `wandb login`",
        ("wandb", "Weights & Biases", "WANDB_API_KEY"),
    ),
)


def _login(e: Evidence) -> Cause | None:
    if e.partly:
        return None
    for who, pattern, names in _LOGINS:
        match = re.search(pattern, e.output)
        if match is None:
            continue
        where = e.at(match.start())
        needs = f"{where or 'It'} needs a login at {who}"
        said = e.facts.documented(*names)
        if said:
            return Cause(
                "login",
                f"{needs}, as {said} says.",
                "known",
                ("Only you have such an account.",),
                where=where,
                subject=who,
            )
        return Cause(
            "login",
            f"{needs}, and nothing tells people about it.",
            fix=("Say in the README which account people need, and how to log in.",),
            where=where,
            subject=who,
        )
    return None


# A refused connection to this computer is about a missing service, not about the internet.
_FAR: Final = r"(?!localhost|127\.|0\.0\.0\.0|\[?::1)"
_BUSY: Final = r"(?:429|50[0234])"
_NETWORK: Final = (
    r"Temporary failure (?:in name resolution|resolving)",
    r"Could not resolve host",
    r"getaddrinfo (?:EAI_AGAIN|ENOTFOUND)",
    r"Network is unreachable",
    r"\bno such host\b",
    r"(?:Read|Connect)TimeoutError",
    r"net/http: TLS handshake timeout",
    r"(?:Connection|Operation|operation) timed out",
    r"SSL: CERTIFICATE_VERIFY_FAILED",
    r"\b(?:502 Bad Gateway|503 Service|504 Gateway|429 Too Many Requests)",
    # curl, also inside git, Composer and Cargo
    r"\bcurl(?: error |: \(| )(?:6|7|18|28|35|52|55|56|92)\b",
    rf"Failed to connect to {_FAR}\S+ port (?:80|443)\b",
    rf"HTTP [Ee]rror {_BUSY}\b|returned error: {_BUSY}\b",
    r"\bAPI rate limit exceeded\b|GitHub API limit \([^)\n]*\) is exhausted",
    # apt
    rf"Could not connect to {_FAR}\S+:(?:80|443)\b",
    r"Mirror sync in progress|Hash Sum mismatch",
    # pip and uv
    r"\('Connection (?:broken|aborted)|\bIncompleteRead\(",
    rf"error sending request for url \(https?://{_FAR}",
    # npm, pnpm and Yarn
    r"npm (?:error|ERR!) network\b",
    r"npm (?:error|ERR!) (?:code|errno) (?:E?SOCKET\w*|ETIMEDOUT|ECONNRESET|ENOTFOUND|EAI_AGAIN|"
    rf"E{_BUSY})",
    rf"\bERR_PNPM_(?:META_)?FETCH_(?:FAIL|{_BUSY})",
    r"trouble with your network connection",
    # Cargo, NuGet and Bundler
    r"network failure seems to have happened",
    r"\bNU1301: [^\n]*api\.nuget\.org",
    r"Could not reach host|Gem::RemoteFetcher::FetchError: (?:timed out|too many)",
    # Maven, Gradle and Go name the address in the same line
    rf"https?://{_FAR}[^\n]{{0,300}}(?:[Cc]onnection (?:reset|refused)|timed out|i/o timeout|"
    rf"unexpected EOF|[Ss]tatus code:? {_BUSY}\b)",
)


def _network(e: Evidence) -> Cause | None:
    if e.partly:
        return None
    match = _starts(e.output, *_NETWORK)
    if match is None:
        return None
    line = _line_at(e.output, match.start())
    return _room("network", "A download failed, so this says nothing about the project.", line)


# --- files that were not committed -----------------------------------------------------

_LANGUAGE_WORDS: Final = {"python": "imports", "node": "imports", "rust-module": "declares"}
_SECRET_FILE: Final = re.compile(
    r"(?:^|/)(?:\.env(?:\..*)?|.*(?:credential|secret|service[-_]?account|private[-_]?key|token)s?"
    r"[^/]*\.(?:json|ya?ml|txt|pem|key|toml|ini)|id_\w+|.*\.(?:pem|key|p12|pfx))$",
    re.IGNORECASE,
)
_BUILD_OUTPUT: Final = re.compile(
    r"(?:^|/)(?:dist|build|out|lib|libs|target|generated|gen|\.next|coverage|bin|obj|es|esm|cjs|"
    r"(?:dist|build|out)[-_]\w[\w-]*)/"
)


def _missing_file(e: Evidence) -> Cause | None:
    """Something exists on one computer only, under another name or outside the project."""

    for miss in e.misses:
        cause = absent_file(e, miss)
        if cause is not None and cause.key not in e.known:
            return cause
    return _missing_by_name(e)


def absent_file(e: Evidence, miss: Miss) -> Cause | None:
    """Why a file that belongs to the project is not there for other people."""

    absent = e.facts.absent(e.candidates(miss))
    return _absent(e, miss, absent) if absent is not None else None


# A call that writes a file.
_WRITES: Final = re.compile(
    r"\b(?:dump|save\w*|to_(?:csv|json|pickle|parquet|excel|feather|hdf|file)|write\w*|export\w*|"
    r"imwrite|urlretrieve|copy\w*|move)\s*\(|"
    r"\bopen\([^)\n]*,\s*(?:mode\s*=\s*)?['\"][wax]b?\+?['\"]"
)
_GET_FIRST: Final = re.compile(
    r"download|kaggle|drive\.google|zenodo|figshare|hugging ?face|dropbox|mediafire|mega\.nz|"
    r"onedrive|sharepoint|obtain|\bplace\b|\bput\b|\bcopy\b|\bsave\b|unzip|\bextract\b|\bown\b",
    re.IGNORECASE,
)
_GET_DATA: Final = re.compile(
    r"\b(?:download|get|obtain|fetch)\b[^\n]{0,120}\b(?:data ?sets?|data|models?|weights|"
    r"checkpoints?|embeddings|corpus|images?|videos?)\b|\b(?:data ?sets?|data|models?|weights|"
    r"checkpoints?|embeddings|corpus)\b[^\n]{0,120}\b(?:downloaded|available|found|obtained)\b",
    re.IGNORECASE,
)
_DATA_FILE: Final = re.compile(
    r"\.(?:csv|tsv|jsonl?|parquet|feather|h5|hdf5|pkl|pickle|joblib|pth?|onnx|ckpt|safetensors|"
    r"weights|bin|np[zy]|zip|tar|t?gz|jpe?g|png|mp4|avi|wav|mp3|xlsx?|db|sqlite3?|xml|model|names|"
    r"cfg|tflite|pb|keras|dat|mat|nii|dcm|geojson|shp)$",
    re.IGNORECASE,
)


def _elsewhere(e: Evidence, name: str, where: str, repairs: tuple[Repair, ...]) -> Cause | None:
    """A file that people make or download before they start the program."""

    maker = _maker(e, name, re.sub(r":\d+$| cell \[\d+\]$", "", where))
    if maker is not None:
        said = e.facts.documented(maker, posixpath.basename(maker))
        runner = re.match(r"(?:uv|poetry|pdm|pipenv) run ", e.step.command)
        command = f"python {maker}"
        if not repairs and not maker.endswith(".ipynb"):
            repairs = (Repair("run", (f"{runner[0] if runner else ''}{command}",)),)
        return Cause(
            "run-first",
            f"{where or 'It'} needs {name}, which {maker} creates.",
            "known" if said else "project",
            details=() if said else (f"Nothing tells people to start {maker} first.",),
            fix=(f"Say in the README that people start {maker} first, or add {name}.",),
            where=where,
            subject=name,
            repairs=repairs,
        )
    said = _told_to_get(e, name)
    if said is None:
        return None
    return Cause(
        "missing-file",
        f"{where or 'It'} needs {name}, which {said} tells people to get first.",
        "known" if repairs else "room",
        where=where,
        subject=name,
        repairs=repairs,
    )


def _maker(e: Evidence, name: str, user: str) -> str | None:
    """Another program of the project that writes this file."""

    base = posixpath.basename(name)
    if e.part.language != "python" or len(base) < 4:
        return None
    here = e.facts.here
    texts = {path: here.text(path) or "" for path in here.match("*.py")[:500]}
    for path in here.match("*.ipynb")[:50]:
        book = e.facts.tree.notebook(here.full(path))
        texts[path] = "\n".join(book.cells) if book is not None else ""
    named = re.compile(rf"\b(\w+)\s*[:=][^\n=]*[/\"']{re.escape(base)}[\"']")
    variables = {match[1] for text in texts.values() for match in named.finditer(text)}
    words = "|".join([re.escape(base), *(rf"\b{re.escape(item)}\b" for item in variables)])
    writes = re.compile(rf"^(?=.*(?:{words}))(?=.*(?:{_WRITES.pattern})).*$", re.MULTILINE)
    for path, text in texts.items():
        if here.full(path) != user and writes.search(text) and _starts_by_itself(path, text):
            return path
    return None


def _starts_by_itself(path: str, text: str) -> bool:
    """Whether a file does something when it is started, unlike a module of functions."""

    if path.endswith(".ipynb"):
        return True
    try:
        body = ast.parse(text).body
    except (SyntaxError, ValueError, RecursionError):
        return False
    return any(
        isinstance(node, ast.If | ast.For | ast.With | ast.While | ast.Try)
        or isinstance(node, ast.Expr)
        and isinstance(node.value, ast.Call)
        for node in body
    )


def _told_to_get(e: Evidence, name: str) -> str | None:
    """The document that tells people where to get a file."""

    folder, _, base = name.strip("./").rpartition("/")
    data = bool(_DATA_FILE.search(base)) or "." not in base
    for path, text in e.facts.documents.items():
        if not re.search(r"\.(?:md|rst|txt|adoc|mdx)$|/?[A-Z]+$", path):
            continue
        for term in (base, f"{folder}/" if folder else ""):
            for match in re.finditer(re.escape(term), text) if term else ():
                around = text[max(0, match.start() - 300) : match.end() + 300]
                if _GET_FIRST.search(around):
                    return path
        for match in _GET_DATA.finditer(text) if data else ():
            if "http" in text[max(0, match.start() - 200) : match.end() + 300]:
                return path
    return None


def _absent(e: Evidence, miss: Miss, absent: Absent) -> Cause | None:
    where = e.where(miss)
    shown = absent.actual.rstrip("/") if absent.reason == "left out" else absent.path
    verb = _LANGUAGE_WORDS.get(miss.kind, "uses")
    if absent.reason == "case":
        return _wrong_case(e, miss, absent, where)
    if absent.reason == "submodule":
        return Cause(
            "submodule",
            f"{absent.actual} is a git submodule, which a plain git clone leaves empty.",
            fix=(
                "Tell people in the README to clone with: git clone --recurse-submodules",
                "They can repair an existing clone with: git submodule update --init",
            ),
            where=where,
            subject=absent.actual,
        )
    if absent.reason == "outside":
        return Cause(
            "outside",
            _sentence(
                where,
                f"needs {absent.path}, which is outside the project.",
                f"It needs {absent.path}, which is outside the project.",
            ),
            fix=(f"Move what is needed from {absent.path} into the project.",),
            where=where,
            subject=absent.path,
        )
    if absent.reason == "ignored" and (_is_build_output(miss, absent) or _installed(absent.path)):
        return None
    if _SECRET_FILE.search(shown):
        return _secret_file(e, shown, where)
    place_ = "git" if absent.reason == "left out" else "the repository"
    name = relative(miss.name, e.project)
    repairs = (Repair("files", (absent.actual,)),) if absent.reason == "left out" else ()
    source = None
    if absent.reason == "ignored":
        source = _made_from(e, absent.path) or _made_by(e, absent.path, where)
    if source is not None:
        return Cause(
            "generated",
            f"{where or 'It'} needs {shown}, which a step of the project makes, as {source} shows. "
            "This check did not run that step.",
            "room",
            where=where,
            subject=shown,
        )
    other = _elsewhere(e, name, where, repairs) if miss.kind == "file" else None
    if other is not None:
        return other
    if name == shown or name.startswith(shown + "/") and miss.kind == "file":
        rest = f"{verb} {name}, which is not in {place_}."
    else:
        rest = f"{verb} {miss.name}, but {shown} is not in {place_}."
    headline = _sentence(where, rest, f"{shown} is needed, but it is not in {place_}.")
    rule = absent.rule
    details: tuple[str, ...] = ()
    if rule is not None:
        details = (
            f"{rule.file} line {rule.line} excludes it: {rule.pattern}"
            if rule.file
            else f"Your own global git ignore file excludes it: {rule.pattern}",
        )
    elif absent.reason == "left out":
        details = ("It exists on this computer only.",)
    command = f"git add {'-f ' if rule else ''}{_quoted(shown)}"
    return Cause("not-committed", headline, "project", details, (command,), where, shown, repairs)


def _installed(path: str) -> bool:
    """Whether a package manager fills the folder."""

    return bool(re.search(r"(?:^|/)(?:node_modules|bower_components|site-packages|Pods)/", path))


# What a generator writes, and the files that it reads.
_SOURCES: Final[tuple[tuple[str, tuple[str, ...]], ...]] = (
    (r"(?:\.d)?\.[cm]?js$", (".ts", ".mts", ".cts", ".tsx", ".coffee", ".proto", ".pegjs")),
    (r"\.css$", (".scss", ".sass", ".less", ".styl")),
    (r"_pb2?(?:_grpc)?\.(?:py|js|d\.ts)$|\.pb\.(?:go|h|cc)$", (".proto",)),
    (r"\.(?:cpp|cc|c)$", (".pyx", ".y", ".l", ".ypp")),
    (r"\.tab\.h$", (".y", ".ypp")),
    (r"$", (".in", ".template", ".tmpl", ".j2", ".tpl")),
)


def _made_from(e: Evidence, path: str) -> str | None:
    """The file next to it, or with the same name, from which a generator makes a file."""

    folder, base = posixpath.split(path)
    for pattern, endings in _SOURCES:
        stem = re.sub(pattern, "", base)
        if stem == base and pattern != "$":
            continue
        for ending in endings:
            name = posixpath.join(folder, stem + ending)
            if name in e.facts.tree.entries:
                return name
            near = "" if ending == ".proto" else f"{folder}/"
            for other in e.facts.tree.entries:
                if other.startswith(near) and posixpath.basename(other) == stem + ending:
                    return other
    if len(folder) > 5:
        for other in e.facts.tree.entries:
            if _BUILDS.fullmatch(other) and folder in (e.facts.tree.text(other) or ""):
                return other
    return None


def _made_by(e: Evidence, path: str, user: str) -> str | None:
    """The script of the project, or of its workflow, that writes this file."""

    base = re.escape(posixpath.basename(path))
    folder, inner = e.facts.folder, relative(path, e.facts.folder)
    manifest = e.facts.here.json("package.json")
    scripts = manifest.get("scripts") if isinstance(manifest, dict) else None
    output = re.compile(rf"(?:\s-o|--out\S*|>)[ =]*['\"]?(?:\./)?{re.escape(inner)}/?(?![\w.-])")
    for name, command in scripts.items() if isinstance(scripts, dict) else ():
        if output.search(str(command)):
            where = "package.json" if folder == "." else f"{folder}/package.json"
            return f"{name} in {where}"
    if "." not in base:
        return None
    writes = re.compile(
        r"\bwrite\w*\(|\.write\b|\btee\s|--out|\bdump\(|>\s*[\w./\"'$]", re.IGNORECASE
    )
    for other in e.facts.tree.entries:
        if not re.match(r"(?:.*/)?(?:scripts?|tools|ci|\.github/workflows)/[^/]+$", other):
            continue
        if other == re.sub(r":\d+$", "", user):
            continue
        text = e.facts.tree.text(other) or ""
        if re.search(rf"(?<![\w.-]){base}(?![\w-])", text) and writes.search(text):
            return other
    return None


_BUILDS: Final = re.compile(
    r"(?:(?:build|gulpfile|gruntfile|codegen|generate)[\w.-]*\.(?:[cm]?[jt]s|py|sh)|makefile|"
    r"(?:scripts?|tools)/[^/]+)",
    re.IGNORECASE,
)


def missing_folder(e: Evidence, miss: Miss, path: str) -> Cause | None:
    """A package of the project itself that nobody else has."""

    absent = e.facts.absent([path])
    if absent is None:
        return None
    cause = _absent(e, miss, absent)
    return cause if cause is not None and cause.key not in e.known else None


_USUAL_RULES: Final[frozenset[str]] = frozenset(
    """build dist lib lib64 libs env venv ENV .venv var parts sdist wheels target eggs downloads
    develop-eggs site out bin obj share data tmp temp logs coverage *.log *.pyc *.so""".split()
)


def _is_build_output(miss: Miss, absent: Absent) -> bool:
    """Ignored because a build makes it, or because a template ignores common names."""

    pattern = absent.rule.pattern.strip("/") if absent.rule else ""
    package = miss.kind in {"python", "python-name"} and pattern in _USUAL_RULES
    return package or bool(_BUILD_OUTPUT.search(absent.path + "/"))


def _missing_by_name(e: Evidence) -> Cause | None:
    """Languages that report a class or function instead of a file."""

    endings = {
        "java-class": (".java", ".kt", ".scala"),
        "dotnet": (".cs", ".fs"),
        "php": (".php",),
        "swift": (".swift",),
    }
    for miss in e.misses:
        if miss.kind not in endings:
            continue
        name = re.split(r"[\\.]", miss.name)[-1]
        found = _left_out_file(e, tuple(name + ending for ending in endings[miss.kind]))
        if found is None:
            continue
        absent = Absent("left out", found, found, e.facts.ignored(found))
        cause = _absent(e, miss, absent)
        if cause is not None and cause.key not in e.known:
            return cause
    match = re.search(
        r"(?P<user>[\w./-]+\.go):(?P<line>\d+):\d+: undefined: \w+", e.output
    ) or re.search(r"(?P<user>[\w./-]+)(?::\d+)?: undefined reference to `\w+", e.output)
    if match is not None:
        endings_ = (".go",) if match["user"].endswith(".go") else (".c", ".cpp", ".cc")
        folder = posixpath.dirname(match["user"].removeprefix("./"))
        for item in e.facts.tree.left_out:
            if item.endswith(endings_) and posixpath.dirname(item) == folder:
                line = int(match.groupdict().get("line") or 0)
                miss = Miss("file", item, match.start(), match["user"].removeprefix("./"), line)
                absent = Absent("left out", item, item, e.facts.ignored(item))
                cause = _absent(e, miss, absent)
                if cause is not None and cause.key not in e.known:
                    return cause
    return None


def _left_out_file(e: Evidence, names: tuple[str, ...]) -> str | None:
    root = getattr(e.facts.tree, "root", None)
    for item in e.facts.tree.left_out:
        if item.endswith("/") and root is not None:
            for index, path in enumerate((root / item).rglob("*")):
                if path.name in names:
                    return str(path.relative_to(root).as_posix())
                if index > 2000:
                    break
        elif posixpath.basename(item) in names:
            return item
    return None


def _secret_file(e: Evidence, shown: str, where: str) -> Cause:
    documented = e.facts.documented(posixpath.basename(shown))
    headline = _sentence(
        where,
        f"needs {shown}, which holds secrets and is rightly not in git.",
        f"It needs {shown}, which holds secrets and is rightly not in git.",
    )
    if documented:
        return Cause(
            "secret-file", headline, "known", (f"{documented} mentions it.",), (), where, shown
        )
    return Cause(
        "secret-file",
        headline,
        "project",
        ("Nothing tells other people how to create it.",),
        (f"Describe {shown} in the README, or add an example without real values.",),
        where,
        shown,
    )


def _wrong_case(e: Evidence, miss: Miss, absent: Absent, where: str) -> Cause:
    actual = posixpath.basename(absent.actual)
    wanted = posixpath.basename(absent.path)
    if actual.lower() == wanted.lower() and actual != wanted:
        shown = f"named {actual}"
    else:
        shown = f"in {absent.actual}"
    copy = f"cp -r {_quoted(absent.actual)} {_quoted(absent.path)}"
    folder = posixpath.dirname(absent.path)
    if folder:
        copy = f"mkdir -p {_quoted(folder)} && {copy}"
    return Cause(
        "letter-case",
        _sentence(
            where,
            f"uses {miss.name}, but the file is {shown}.",
            f"{miss.name} is used, but the file is {shown}.",
        ),
        details=("Windows and macOS ignore the difference between a and A. Linux does not.",),
        fix=(f"Write the name exactly as the file has it: {absent.actual}",),
        where=where,
        subject=absent.path,
        repairs=(Repair("project", (copy,)),),
        edits=case_edits(where, miss.name, absent.actual),
    )


def respelled(name: str, actual: str) -> str | None:
    """``./Helper`` as the file ``src/helper.js`` is really spelled."""

    core = re.sub(r"^(?:\.{0,2}/|[@~#]/)+", "", name.replace("\\", "/"))
    position = actual.lower().rfind(core.lower())
    if not core or position < 0:
        return None
    return name[: len(name) - len(core)] + actual[position : position + len(core)]


def case_edits(where: str, name: str, actual: str) -> tuple[Edit, ...]:
    """The change of one line that corrects the letter case of a name."""

    file, _, line = where.rpartition(":")
    new = respelled(name, actual)
    if not file or not line.isdigit() or new is None or new == name:
        return ()
    return (Edit("replace", file, new, int(line), name),)


def _quoted(path: str) -> str:
    return path if re.fullmatch(r"[\w./@%+,:-]+", path) else "'" + path.replace("'", r"'\''") + "'"


# --- the first line of every program ---------------------------------------------------


def _line_endings(e: Evidence) -> Cause | None:
    match = _starts(
        e.output,
        r"^(?P<a>\S+): (?:line \d+: )?\$'\\r'",
        r"env: [‘'\"]?\w+\\r[’'\"]?: No such file",
        r"\^M: bad interpreter",
        r"^(?P<b>\S+): (?:line )?\d+: \S*\r?: not found\r",
        r"(?P<unclear>\S+): cannot execute: required file not found",
    )
    if match is None:
        return None
    script = _own_script(e, next((v for v in match.groupdict().values() if v), ""))
    if not script or match["unclear"] and not _first_line(e, script).endswith(b"\r"):
        return None
    pattern = "*" + posixpath.splitext(script)[1] if "." in script else posixpath.basename(script)
    return Cause(
        "line-endings",
        f"{script} has Windows line endings, so Linux and macOS cannot run it.",
        fix=(
            f'echo "{pattern} text eol=lf" >> .gitattributes',
            "git add --renormalize .",
        ),
        where=script,
        subject=script,
        repairs=(Repair("project", (rf"sed -i 's/\r$//' {_quoted(script)}",)),),
    )


_NOT_UTF_8: Final[tuple[tuple[str, str, re.Pattern[str]], ...]] = (
    (
        ".java",
        "Java",
        re.compile(r"\.java:\[?\d+[\d,]*\]?:? (?:error: )?unmappable character[^\n]* UTF-?8"),
    ),
    (
        ".py",
        "Python",
        re.compile(
            r"SyntaxError: (?:Non-UTF-8 code starting with|"
            r"\(unicode error\) 'utf-8' codec can't decode byte)"
        ),
    ),
)


def _encoding(e: Evidence) -> Cause | None:
    """Source files in an old encoding, which only some computers read."""

    for suffix, language, pattern in _NOT_UTF_8:
        match = pattern.search(e.output)
        if match is None:
            continue
        files = []
        for path, entry in e.facts.tree.entries.items():
            if not path.endswith(suffix) or entry.link is not None or entry.size > 400_000:
                continue
            try:
                e.facts.tree.read(path).decode("utf-8")
            except UnicodeDecodeError:
                files.append(path)
        if not files:
            continue
        others = f" and {len(files) - 1} more files are" if len(files) > 2 else " is"
        what = f"{files[0]} and {files[1]} are" if len(files) == 2 else files[0] + others
        names = " ".join(_quoted(path) for path in files)
        change = "iconv -f CP1252 -t UTF-8 $f > /tmp/text && cat /tmp/text > $f"
        return Cause(
            "encoding",
            f"{what} saved in an old Windows encoding, and {language} reads UTF-8.",
            details=("Java before version 18 read it on Windows only.",) * (language == "Java"),
            fix=(f"Save {'it' if len(files) == 1 else 'them'} as UTF-8 in your editor.",),
            where=files[0],
            subject=files[0],
            repairs=(
                Repair("project", (f"for f in {names}; do {change}; done".replace("$f", '"$f"'),)),
            ),
        )
    return None


def _own_script(e: Evidence, name: str) -> str:
    """The project's script with this name, or the one that the step's command runs."""

    script = name.removeprefix(e.project + "/").removeprefix("./")
    if script in e.facts.tree.entries:
        return script
    for word in re.findall(r"[\w./-]+", e.step.command):
        path = posixpath.normpath(posixpath.join(e.step.folder, word))
        if path in e.facts.tree.entries:
            return path
    return ""


def _first_line(e: Evidence, script: str) -> bytes:
    path = e.facts.tree.follow(script)
    return e.facts.tree.read(path).split(b"\n", 1)[0] if path else b""


def _interpreter(e: Evidence) -> Cause | None:
    """The program named in the first line of a script is not there."""

    from .packages import program_cause

    match = _starts(
        e.output,
        r"(?P<script>\S+): cannot execute: required file not found",
        r"(?P<other>\S+): \S*/(?P<name>[\w.+-]+): bad interpreter: No such file",
    )
    if match is None:
        return None
    script = _own_script(e, match["script"] or match["other"])
    asked = re.match(rb"#!\s*(\S+)", _first_line(e, script)) if script else None
    name = match["name"] or posixpath.basename(asked[1].decode("utf-8", "replace") if asked else "")
    return program_cause(e, name, script) if name else None


def _not_executable(e: Evidence) -> Cause | None:
    for match in re.finditer(
        r"(?P<a>[\w./-]+): Permission denied|Permission denied: '(?P<b>[^'\n]+)'", e.output
    ):
        name = (match["a"] or match["b"]).replace(e.project + "/", "")
        path = posixpath.normpath(posixpath.join(e.step.folder, name))
        for item in (path, posixpath.normpath(name)):
            entry = e.facts.tree.entries.get(item)
            if entry is not None and not entry.executable and entry.link is None:
                return Cause(
                    "not-executable",
                    f"{item} is not marked as a program, so Linux and macOS refuse to run it.",
                    details=("Windows does not have this mark, so it is easy to miss.",),
                    fix=(_make_executable(e, item),),
                    where=item,
                    subject=item,
                    repairs=(Repair("project", (f"chmod +x {_quoted(item)}",)),),
                )
    return None


def _make_executable(e: Evidence, path: str) -> str:
    # Windows cannot mark a file, so there only git can.
    windows = sys.platform == "win32" or not e.facts.tree.own
    return f"{'git update-index --chmod=+x' if windows else 'chmod +x'} {_quoted(path)}"


# --- settings --------------------------------------------------------------------------

_NOT_VARIABLES: Final[frozenset[str]] = frozenset(
    """ERROR WARNING WARN FAILED FAILURE NOTE INFO DEBUG TODO NULL NONE HTTP HTTPS JSON URL API
    TRUE FALSE PATH HOME ASSERT EXPECTED ACTUAL FILE THE NOT AND FOR SQL GET POST PUT DELETE
    ENOENT EACCES README LICENSE UTF ASCII HTML XML CSV PDF JAVA_HOME PYTHON LIBCLANG_PATH
    TF_ENABLE_ONEDNN_OPTS TF_CPP_MIN_LOG_LEVEL""".split()
)
_NAME: Final = r"['\"`]?(?P<{0}>[A-Z][A-Z0-9]*(?:_[A-Z0-9]+)+|[A-Z]{{4,}})['\"`]?"
_VARIABLES: Final[tuple[re.Pattern[str], ...]] = tuple(
    re.compile(pattern)
    for pattern in (
        r"KeyError: '(?P<a>[A-Z][A-Z0-9_]+)'",
        r"key not found: \"(?P<a>[A-Z][A-Z0-9_]+)\"",
        r"UndefinedValueError: (?P<a>\w+) not found",
        r"Set the (?P<a>[A-Z][A-Z0-9_]+) environment variable",
        r"Environment variable \"(?P<a>\w+)\" (?:not set|is required)",
        r"environment variable `(?P<a>\w+)` not defined",
        r"Could not resolve placeholder '(?P<a>[A-Z][A-Z0-9_]+)'",
        r"[Ee]nv(?:ironment)?[ _-]?var(?:iable)?s?\b[^\nA-Z]{0,40}" + _NAME.format("a"),
        _NAME.format("a") + r" (?:environment|env)\b",
        _NAME.format("a")
        + r" (?:is |was |has |must be |needs to be )?(?:not (?:been )?(?:set|defined|provided|"
        r"configured|found)|missing|required|undefined|set in)\b",
        r"[Mm]issing (?:required )?(?:config\w* |setting |value )?(?:for )?" + _NAME.format("a"),
        r"\b[Ss]et (?:the |your )?" + _NAME.format("a") + r" (?:in|to|as|before|first)\b",
    )
)


# "KEY is not set. Falling back to the demo" does not stop anything.
_ONLY_SAID: Final = re.compile(
    r"\bwill (?:fail|be|use|not)\b|\bfall(?:s|ing)? back\b|\bskip\w*|\boptional|\bdisabl|"
    r"\bdefault(?:s|ing)\b|\bwarn(?:ing)?\b|\bto enable\b|^↓",
    re.IGNORECASE,
)
_STOPS: Final = re.compile(r"Error\b|Exception\b|\bpanic|\bfatal\b|\berror:")
_EMPTY_VARIABLE: Final = re.compile(
    r"^(?:-+> *\d+)? *os\.environ\[['\"](?P<to>\w+)['\"]\] *=(?P<value>[^\n]*)$(?=[\s\S]*?"
    r"TypeError: str expected, not NoneType)",
    re.MULTILINE,
)


def _variable(e: Evidence) -> Cause | None:
    if empty := _EMPTY_VARIABLE.search(e.output):
        # os.environ["KEY"] = os.getenv("KEY")
        read = re.search(r"(?:getenv|environ\.get)\(['\"](\w+)", empty["value"])
        name = read[1] if read else empty["to"]
        return _variable_cause(e, name, variable_use(e.facts, name) or "")
    for number, pattern in enumerate(_VARIABLES):
        for match in pattern.finditer(e.output):
            name = str(match["a"])
            if name in _NOT_VARIABLES or dict(e.part.env).get(name):
                continue
            line = _line_at(e.output, match.start())
            if _ONLY_SAID.search(line) and not _STOPS.search(line):
                continue
            used = variable_use(e.facts, name)
            if number == 0 and "environ" not in e.output[max(0, match.start() - 900) :]:
                continue
            if used is None and number not in {2, 3, 4, 5, 7, 8}:
                continue
            if used is None and number == 8 and "_" not in name:
                # "JNDI environment is not available" is not about a variable.
                continue
            name = _asked_for(e, name, line)
            used = variable_use(e.facts, name)
            return _variable_cause(e, name, used or e.at(match.start()))
    settings = re.search(
        r"validation errors? for (\w*(?:Settings|Config|Env)\w*)\n(\w+)\n\s+[Ff]ield required",
        e.output,
    )
    if settings:
        name = settings[2].upper()
        return _variable_cause(e, name, variable_use(e.facts, settings[2]) or settings[1])
    return None


def _asked_for(e: Evidence, name: str, line: str) -> str:
    """Of several variables in one message, the one that this project speaks about."""

    found = re.findall(r"\b[A-Z][A-Z0-9]*(?:_[A-Z0-9]+)+\b", line)
    names: list[str] = [one for one in dict.fromkeys(found) if one not in _NOT_VARIABLES]
    if len(names) < 2 or name not in names:
        return name
    documented = (one for one in names if e.facts.variable_documented(one))
    used = (one for one in names if variable_use(e.facts, one))
    return next(documented, None) or next(used, None) or names[0]


def _variable_cause(e: Evidence, name: str, where: str) -> Cause:
    documented = e.facts.variable_documented(name)
    needs = _sentence(where, f"needs the variable {name}", f"It needs the variable {name}")
    if documented:
        return Cause(
            "variable",
            f"{needs}, as {documented} says.",
            "known",
            ("Only you know a value that works.",),
            (f"worksthere --env {name}=...",),
            where,
            name,
        )
    example = e.facts.env_example or ".env.example"
    return Cause(
        "variable",
        f"{needs}, and nothing tells people to set it.",
        "project",
        (),
        (f"Add {name}= to {example} and explain it in the README.",),
        where,
        name,
        edits=(Edit("append", e.facts.here.full(example), f"{name}="),),
    )


_CODE: Final = re.compile(r"\.(?:py|ipynb|[cm]?[jt]sx?|vue|svelte|go|rs|java|kt|rb|php|cs|exs?)$")


def variable_use(facts: Facts, name: str) -> str | None:
    """The first line of the project's code that reads a variable."""

    pattern = re.compile(rf"\b{re.escape(name)}\b")
    reads = re.compile(rf"(?i:env|config|settings|flags)[^\n]{{0,60}}\b{re.escape(name)}\b")
    mentioned: str | None = None
    for path, entry in facts.tree.entries.items():
        if not _CODE.search(path) or entry.size > 400_000 and not path.endswith(".ipynb"):
            continue
        text = facts.tree.code(path)
        match = pattern.search(text) if text else None
        if text and match:
            # Another place may only pass it on, such as the settings of a hosting service.
            read = reads.search(text)
            spot = facts.tree.spot(path, text.count("\n", 0, (read or match).end()) + 1)
            if read and not path.startswith("."):
                return spot
            mentioned = mentioned or spot
    return mentioned


# --- services --------------------------------------------------------------------------

_REFUSED: Final = re.compile(
    r"(?:ECONNREFUSED|[Cc]onnection refused|[Cc]ould not connect|[Cc]an't connect|"
    r"Connection to [\w.-]+:\d+ refused|"
    r"actively refused|failed: Connection refused|connect: connection refused|"
    r"connection to server on socket)"
)


def _service(e: Evidence) -> Cause | None:
    from .system import PORTS

    for match in _REFUSED.finditer(e.output):
        around = e.output[max(0, match.start() - 300) : match.end() + 200]
        ports = [int(port) for port in re.findall(r"(?:port |:)(\d{4,5})\b", around)]
        name = next((PORTS[port] for port in ports if port in PORTS), None)
        if name is None:
            name = _named_service(around)
        if name is not None:
            return _service_cause(e, name, match.start())
    lookup = re.search(
        r"(?:could not translate host name \"|getaddrinfo (?:ENOTFOUND|EAI_AGAIN) |"
        r"Could not resolve host:? '?|no such host[^\n]*lookup |lookup )([\w-]+)\b(?!\.)",
        e.output,
    )
    if lookup:
        from .system import known_service

        host = lookup[1]
        known = known_service(host)
        if host in e.facts.compose_services:
            known = e.facts.compose_services[host][0]
        if known is not None:
            return _service_cause(e, known, lookup.start(), host)
    return None


_OWN_SERVER: Final = re.compile(
    r"(?:ECONNREFUSED|[Cc]onnection refused|[Tt]imed out waiting for|ERR_CONNECTION_REFUSED)"
    r"[^\n]{0,80}?(?P<address>(?:localhost|127\.0\.0\.1|\[?::1\]?):\d{2,5})|"
    r"(?P<before>(?:localhost|127\.0\.0\.1):\d{2,5})[^\n]{0,60}(?:refused|ECONNREFUSED)"
)


def _own_server(e: Evidence) -> Cause | None:
    """Tests that talk to the program itself, which has to be started first."""

    match = _OWN_SERVER.search(e.output) if e.step.name == "test" else None
    if match is None and e.step.name == "test" and len(_REFUSED.findall(e.output)) >= 3:
        return Cause(
            "own-server",
            "Its tests talk to a program that was not running here.",
            "room",
            details=("They may need the project itself to be started first, in another terminal.",),
        )
    if match is None:
        return None
    address = (match["address"] or match["before"]).replace("127.0.0.1", "localhost")
    return Cause(
        "own-server",
        f"Its tests talk to a program at {address}, and nothing was running there.",
        "room",
        details=("They may need the project itself to be started first, in another terminal.",),
        subject=address,
    )


def _named_service(text: str) -> str | None:
    for pattern, name in (
        (r"psycopg|postgres|libpq|PG::", "postgres"),
        (r"mysql|mariadb|SQLSTATE\[HY000\] \[2002\]", "mysql"),
        (r"redis", "redis"),
        (r"mongo", "mongo"),
        (r"rabbitmq|amqp|pika", "rabbitmq"),
        (r"memcache", "memcached"),
        (r"elasticsearch|elastic_transport", "elasticsearch"),
    ):
        if re.search(pattern, text, re.IGNORECASE):
            return name
    return None


def _service_cause(e: Evidence, name: str, position: int, host: str = "") -> Cause:
    service, documented = e.facts.service(name)
    where = e.at(position)
    port = f" on port {service.ports[0]}" if service.ports else ""
    repairs: tuple[Repair, ...] = ()
    if not e.local:
        repairs = (Repair("service", (host,) if host else (), service),)
    if repairs and "connection to server on socket" in e.output:
        # The service runs beside the project, where it is reached through the network only.
        repairs += (Repair("variable", ("PGHOST=localhost", "PGUSER=postgres")),)
    if documented:
        return Cause(
            "service",
            f"It needs {service.name}{port}, as {documented} says.",
            "known",
            where=where,
            subject=name,
            repairs=repairs,
        )
    return Cause(
        "service",
        f"It needs {service.name}{port}, and nothing tells people to start it.",
        fix=(f"Mention {service.name} in the README, or add a compose.yml that starts it.",),
        where=where,
        subject=name,
        repairs=repairs,
    )


# --- paths of one computer -------------------------------------------------------------

_BACKSLASHES: Final = re.compile(
    r"(?:No such file|[Cc]ould not find (?:a part of the path|file)|[Cc]annot find|not found|"
    r"cannot open|ENOENT)[^\n]*?['\"\u2018 ](?P<name>[\w./ -]*[\w.-](?:\\{1,2}[\w. -]+)+)"
)


def _windows_path(e: Evidence) -> Cause | None:
    """The file is there, and only its path is written in the way of Windows."""

    if e.local and sys.platform == "win32":
        return None
    for match in _BACKSLASHES.finditer(e.output):
        parts = [part for part in re.split(r"[\\/]+", match["name"]) if part]
        written = re.search(r"[^/]*$", match["name"])
        tail = "/".join(parts[-2:])
        if not any(path == tail or path.endswith("/" + tail) for path in e.facts.tree.entries):
            continue
        shown = re.sub(r"\\+", r"\\", written[0] if written else match["name"])
        where = e.at(match.start())
        return Cause(
            "windows-path",
            f"{where or 'It'} uses the path {shown}, which only Windows understands.",
            details=("On Linux and macOS, a backslash is a part of the file's name.",),
            fix=("Write / in paths, which also works on Windows, or let a library join them.",),
            where=where,
            subject=shown,
        )
    return None


HOME_PATH: Final = re.compile(
    r"(?:[A-Za-z]:[\\/]+Users[\\/]+(?!Public|runner|Default)[^\\/\s'\"<>|:*?${}%\[\]]+|"
    r"/(?:Users|home)/(?!dev/|runner|user/|username|you|your|USER|vscode|circleci|travis|ubuntu/|"
    r"linuxbrew|node/|app/|jovyan|nonroot|vagrant|git/|\.|<|\$|\{|\*|_|name\b)"
    r"[A-Za-z][\w.-]*|/content/drive/My ?Drive)[\\/]+[^\s'\"<>|*?]*"
)


def _own_path(e: Evidence) -> Cause | None:
    if e.partly:
        return None
    for match in HOME_PATH.finditer(e.output):
        path = match[0].rstrip(".,;:)]")
        if path.startswith(("/home/dev", e.project)):
            continue
        if "://" in e.output[max(0, match.start() - 3) : match.start() + 1]:
            # A part of an address, such as sqlite:///home/me/a.db in a list of tests.
            if re.search(r"\bPASSED\b|\bok$", _line_at(e.output, match.start())):
                continue
        used = _text_use(e.facts, path)
        if used is not None:
            return own_path(used, path)
    return None


_LISTENS: Final = re.compile(
    r"EADDRNOTAVAIL|(?:Cannot|can't) assign requested address|address is not valid in its context",
    re.IGNORECASE,
)
_HOME_NETWORK: Final = re.compile(
    r"(?<![\d.])(?:192\.168|10\.\d{1,3}|172\.(?:1[6-9]|2\d|3[01]))\.\d{1,3}\.\d{1,3}(?![\d.])"
)


def _own_address(e: Evidence) -> Cause | None:
    """A server that listens on the address of its author's computer."""

    if not _LISTENS.search(e.output):
        return None
    said = {found[0] for found in _HOME_NETWORK.finditer(e.output)}
    for name in e.facts.here.files:
        text = "" if _TEXTS.search(name) else e.facts.here.text(name) or ""
        match = _HOME_NETWORK.search(text)
        if match is None or said and match[0] not in said:
            continue
        full, line = e.facts.here.full(name), text.count("\n", 0, match.start()) + 1
        old = text.splitlines()[line - 1]
        where, address = e.facts.tree.spot(full, line), match[0]
        told = next((doc for doc, words in e.facts.documents.items() if address in words), None)
        if told:
            return Cause(
                "own-address",
                f"{where} listens on {address}, and {told} speaks about this address.",
                "known",
                where=where,
                subject=address,
            )
        change = f"{line}s/{re.escape(address)}/0.0.0.0/"
        return Cause(
            "own-address",
            f"{where} listens on {address}, an address in one person's network.",
            fix=("Listen on 0.0.0.0, which every computer has.",),
            where=where,
            subject=address,
            repairs=(Repair("project", (f"sed -i {shlex.quote(change)} {shlex.quote(full)}",)),),
            edits=(Edit("replace", full, old.replace(address, "0.0.0.0"), line, old),),
        )
    return None


_SYSTEM_FOLDER: Final = re.compile(
    r"/(?:usr|etc|tmp|proc|dev|sys|s?bin|lib\w*|var|run|root|home|opt/hostedtoolcache)(?:/|$)"
)


def literal_use(facts: Facts, path: str) -> tuple[str, str] | None:
    """The longest beginning of an absolute path that stands in a file, and the line."""

    parts = re.split(r"[\\/]+", path.rstrip("/\\"))
    texts = [
        (name, facts.tree.code(name) or "")
        for name, entry in facts.tree.entries.items()
        if entry.link is None and (entry.size <= 400_000 or name.endswith(".ipynb"))
        if not _TEXTS.search(name)
    ]
    for count in range(len(parts), 2, -1):
        start = r"[\\/]+".join(map(re.escape, parts[:count]))
        pattern = re.compile(rf"(?<![\w.~}}]){start}(?![\w-])")
        for name, text in texts:
            match = pattern.search(text)
            if match:
                return facts.tree.spot(name, text.count("\n", 0, match.start()) + 1), match[0]
    return None


_TEXTS: Final = re.compile(r"\.(?:md|rst|txt|log|csv|adoc)$", re.IGNORECASE)


def _fixed_path(e: Evidence) -> Cause | None:
    """An absolute path in the project's code that other computers do not have."""

    if e.partly:
        return None
    for miss in e.misses:
        name = miss.name
        if miss.kind != "file" or not re.match(r"/|[A-Za-z]:[\\/]", name):
            continue
        if _SYSTEM_FOLDER.match(name) or name.startswith((HOME, e.project)):
            continue
        used = literal_use(e.facts, name)
        if used is None:
            continue
        where, path = used
        file = posixpath.basename(re.sub(r":\d+$| cell \[\d+\]$", "", where))
        change = re.compile(
            rf"{re.escape(path)}|\b(?:change|modify|edit|set|adjust|replace|update)\b[^\n]{{0,80}}"
            rf"(?:\bpaths?\b|{re.escape(file)})",
            re.IGNORECASE,
        )
        said = next((doc for doc, text in e.facts.documents.items() if change.search(text)), None)
        if said:
            return Cause(
                "missing-file",
                f"{where} uses {path}, which {said} tells people to prepare.",
                "known",
                where=where,
                subject=path,
            )
        return own_path(where, path)
    return None


def own_path(where: str, path: str) -> Cause:
    shown = path.replace("\\\\", "\\")
    place_ = "in one person's Google Drive" if "/drive/My" in shown else "on one person's computer"
    return Cause(
        "own-path",
        f"{where} uses {shown}, a folder {place_}.",
        fix=("Use a path that starts in the project's own folder.",),
        where=where,
        subject=shown,
    )


def _text_use(facts: Facts, path: str) -> str | None:
    """The first line of the project's files that contains a path."""

    plain = re.sub(r"[\\/]+", "/", path).lower()
    head = "/".join(plain.split("/")[:3])
    for name, entry in facts.tree.entries.items():
        if entry.link is not None or entry.size > 400_000 and not name.endswith(".ipynb"):
            continue
        text = facts.tree.code(name)
        if not text or "sers" not in text and "/home/" not in text:
            continue
        for number, line in enumerate(text.splitlines(), 1):
            if head in re.sub(r"[\\/]+", "/", line).lower():
                return facts.tree.spot(name, number)
    return None


# --- commands that do not exist --------------------------------------------------------


def _script(e: Evidence) -> Cause | None:
    match = _starts(
        e.output,
        r"Missing script: [\"']?(?P<npm>[\w:.-]+)",
        r"ERR_PNPM_NO_SCRIPT\S*\s+Missing script: (?P<pnpm>[\w:.-]+)",
        r"error Command [\"'](?P<yarn>[\w:.-]+)[\"'] not found",
        r"Couldn't find a script named \"(?P<modern>[\w:.-]+)\"",
        r"[Ss]cript not found \"(?P<bun>[\w:.-]+)\"",
        r"Command \"(?P<composer>[\w:.-]+)\" is not defined",
        r"No rule to make target '(?P<make>[\w.-]+)'\.\s+Stop",
        r"Task '(?P<gradle>[\w:.-]+)' not found in",
    )
    if match is None:
        return None
    kind, name = next((k, v) for k, v in match.groupdict().items() if v)
    file = {"make": "Makefile", "composer": "composer.json", "gradle": "build.gradle"}.get(
        kind, "package.json"
    )
    file = e.facts.here.full(file)
    what = {"Makefile": "target", "build.gradle": "task"}.get(posixpath.basename(file), "script")
    source = "" if e.step.source in {file, ""} else f"{e.step.source} uses it."
    return Cause(
        "no-script",
        f"{file} has no {what} named {name}.",
        details=(source,) if source else (),
        fix=(f"Add {name} to {file}, or change the command that calls it.",),
        where=file,
        subject=name,
    )


def _unbuilt(e: Evidence) -> Cause | None:
    """A file that a build makes, but not the build that ran."""

    here = e.facts.here
    for miss in e.misses:
        candidates = e.candidates(miss)
        absent = e.facts.absent(candidates) if candidates else None
        if absent is None or absent.reason != "ignored" or not _is_build_output(miss, absent):
            continue
        name = relative(miss.name, e.project).removeprefix("./")
        folder = absent.path.strip("/").split("/", 1)[0]
        if "/" not in name or miss.kind in {"python", "python-name"}:
            continue
        where = e.where(miss)
        for title, text in (here.json("package.json").get("scripts") or {}).items():
            for command in re.split(r"\s*(?:&&|;)\s*", str(text)):
                made = re.fullmatch(r"node ([\w./-]+\.[cm]?js)", command)
                if not made or folder not in (here.text(made[1].removeprefix("./")) or ""):
                    continue
                said = e.facts.documented(made[1], title)
                return Cause(
                    "run-first",
                    f"{where or 'It'} needs {name}, which {made[1]} creates.",
                    "known" if said else "project",
                    details=() if said else (f"Nothing tells people to start {made[1]} first.",),
                    fix=(f"Say in the README that people start this first: {command}",),
                    where=where,
                    subject=name,
                    repairs=(Repair("run", (command,)),),
                )
    return None


def _app_key(e: Evidence) -> Cause | None:
    """Laravel encrypts with a key that every copy of a project makes for itself."""

    if not re.search(
        r"MissingAppKeyException|No application encryption key has been specified", e.output
    ):
        return None
    command = "php artisan key:generate"
    said = e.facts.documented("key:generate", "composer setup", "composer run setup")
    return Cause(
        "run-first",
        f"It needs an application key, as {said} says."
        if said
        else "It needs an application key, and nothing tells people to make one.",
        "known" if said else "project",
        fix=(f"Mention it in the README: {command}",),
        subject="APP_KEY",
        repairs=(Repair("run", (command,)),),
    )


# --- the order of the rules ------------------------------------------------------------


def _rules() -> Iterator[Rule]:
    from . import cells, changes, packages

    yield from (_memory, _disk, _line_endings, _encoding, _interpreter)
    yield from (_not_executable, _docker, _hardware)
    yield from (
        _compiler_words,
        _apple,
        _visual_studio,
        _older_here,
        _playwright,
        _browser,
        _screen,
        _login,
    )
    yield from (*cells.RULES, _crash, _missing_file)
    yield from (*packages.FIRST, *changes.RULES, *packages.RULES)
    yield from (
        _service,
        _own_server,
        _windows_path,
        _own_path,
        _own_address,
        _fixed_path,
        _app_key,
        _variable,
        _script,
        _unbuilt,
        _time,
        _network,
        _beside,
        _nothing_there,
        _large_files,
    )
    yield from (changes.own_name, packages.compile_error, cells.cell_error)


def _nothing_there(e: Evidence) -> Cause | None:
    """A file that the project itself opens and that is nowhere to be found."""

    if e.partly:
        return _tests_lack_files(e)
    for miss in e.misses:
        if miss.kind != "file" or not e.candidates(miss):
            continue
        where = e.where(miss)
        name = miss.name.replace(e.project + "/", "").removeprefix("./")
        if not where or name.startswith("/"):
            continue
        if "." not in posixpath.basename(name) and not _told_to_get(e, name):
            # A folder without a word about it may be one that the program makes.
            continue
        other = _elsewhere(e, name, where, ())
        if other is not None and other.key not in e.known:
            return other
        return Cause(
            "missing-file",
            f"{where} needs {name}, which is not in the project.",
            fix=(f"Add {name}, or explain in the README where to get it.",),
            where=where,
            subject=name,
        )
    return None


def _tests_lack_files(e: Evidence) -> Cause | None:
    """At least half of the tests that fail look for files that nobody else has."""

    failed = e.counts.failed if e.counts is not None else 0
    # The summary names every test once; an error in an error is printed twice.
    lacking = len(re.findall(r"^FAILED .* - FileNotFoundError: ", e.output, re.MULTILINE))
    lacking = lacking or len(re.findall(r"^E\s+FileNotFoundError: ", e.output, re.MULTILINE))
    lacking = min(lacking, failed)
    names = list(
        dict.fromkeys(
            relative(miss.name, e.project)
            for miss in e.misses
            if miss.kind == "file" and miss.name.startswith(e.project + "/")
        )
    )
    names = [name for name in names if name not in e.facts.tree.entries]
    if not names or lacking * 2 < failed:
        return None
    others = f", and {len(names) - 1} more like it" if len(names) > 1 else ""
    return Cause(
        "missing-file",
        f"{lacking} of {failed} failing tests need files that are not in the project.",
        details=(f"The first one is {names[0]}{others}.",),
        fix=("Add the files, or skip these tests where the files are absent.",),
        subject=names[0],
    )


def _crash(e: Evidence) -> Cause | None:
    """A mistake that ends a Go program at once, so that no test is named."""

    match = _starts(
        e.output,
        r"^fatal error: (?P<why>stack overflow|concurrent map [\w ]+|"
        r"all goroutines are asleep[^\n]*)",
    )
    if match is None or e.step.name != "test":
        return None
    started = re.findall(r"^=== RUN +(\S+)", e.output[: match.start()], re.MULTILINE)
    return Cause(
        "crash",
        f"A test ends the whole program: {match['why']}.",
        details=(f"The last test that started is {started[-1]}.",) if started else (),
        subject=match["why"],
    )


def _beside(e: Evidence) -> Cause | None:
    """A Makefile that needs the folder of another project next to this one."""

    match = _starts(e.output, r"No rule to make target '(?P<name>[^'\n]+)', needed by")
    path = e.facts.here.first("Makefile", "makefile", "GNUmakefile")
    if match is None or path is None:
        return None
    text = e.facts.here.text(path) or ""
    for number, line in enumerate(text.splitlines(), 1):
        found = re.match(r"\s*\w+\s*[:?]?=\s*(\.\./[\w./-]+)", line)
        if found is None:
            continue
        target = posixpath.normpath(posixpath.join(e.facts.folder, found[1]))
        if target.startswith("../"):
            where = e.facts.tree.spot(e.facts.here.full(path), number)
            return Cause(
                "outside",
                f"{where} needs {found[1]}, which is outside the project.",
                fix=(f"Move what is needed from {found[1]} into the project.",),
                where=where,
                subject=found[1],
            )
    return None


def _large_files(e: Evidence) -> Cause | None:
    """Nothing else explains the failure, and some files arrived without their content."""

    files = e.facts.large_file_pointers
    if not files:
        return None
    more = f" and {len(files) - 1} more are" if len(files) > 1 else " is"
    return Cause(
        "large-files",
        f"{files[0]}{more} in Git LFS, and this check does not have the content.",
        "room",
        fix=("Run git lfs pull in the project and check that folder.",),
        where=files[0],
        subject=files[0],
    )


def diagnose(evidence: Evidence) -> Cause | None:
    """The reason for a failure, or ``None`` when nothing proves one."""

    for rule in _rules():
        cause = rule(evidence)
        if cause is not None and cause.key not in evidence.known:
            return cause
    return None


# --- without an explanation ------------------------------------------------------------

_NOISE: Final = re.compile(
    r"^\s*(?:[✔✓] |=+ .* =+$|npm (?:error|ERR!) (?:A complete log|This is related|\s*$|Lifecycle|"
    r"code (?:ELIFECYCLE|\d+)|errno|"
    r"command|path|workspace|location|at |node v|cwd)|error Command failed|"
    r"info Visit|make(?:\[\d+\])?: \*\*\*|"
    r"note: This (?:error|is an issue)|hint: See above|\[ERROR\] *(?:$|To see|Re-run|For more|"
    r"-> |After correcting|\[Help)|[-=_*~]{4,}\s*$|ELIFECYCLE|exit status \d|Caused by:$|"
    r"FAILURE: Build failed|BUILD FAILED|\* (?:Try|Get more)|> Run with|Traceback \(most recent)"
)
_ERROR: Final = re.compile(
    r"(?:^|[\s\[(])(?:error|fatal|panic|exception|failed|failure|cannot|could not|unable to|"
    r"undefined|unresolved|not found|denied|invalid|missing)\b|^\w*(?:Error|Exception)\b|"
    r"\b(?:Error|Exception):|^E  |✖|✘|●|^\s*✗",
    re.IGNORECASE,
)


def _line_at(text: str, position: int) -> str:
    start = text.rfind("\n", 0, position) + 1
    end = text.find("\n", position)
    return " ".join(text[start : end if end >= 0 else len(text)].split())[:200]


def essence(output: str, limit: int = 6) -> list[str]:
    """The few lines of an output that say most about a failure."""

    lines = [line.rstrip() for line in without_marks(output).splitlines()]
    traceback = max(
        (i for i, line in enumerate(lines) if line.startswith("Traceback (")), default=-1
    )
    if traceback >= 0:
        for index in range(traceback + 1, len(lines)):
            line = lines[index]
            if line and not line.startswith((" ", "\t")) and not line.startswith("Traceback"):
                places = [x.strip() for x in lines[traceback:index] if x.startswith("  File ")]
                return [*places[-2:], *(x for x in lines[index : index + limit - 2] if x.strip())]
    telling = [
        index
        for index, line in enumerate(lines)
        if _ERROR.search(line) and not _NOISE.match(line) and len(line) < 2000
    ]
    if telling:
        kept: list[str] = []
        for index in telling:
            text = " ".join(lines[index].split())
            if text and text not in kept:
                kept.append(text)
        # The first errors are the cause, the last ones often only repeat it.
        return kept[:limit]
    rest = [line for line in lines if line.strip() and not _NOISE.match(line)]
    return [" ".join(line.split()) for line in rest[-limit:]]


_FAILED_TEST: Final[tuple[re.Pattern[str], ...]] = tuple(
    re.compile(pattern, re.MULTILINE)
    for pattern in (
        r"^(?:FAILED|ERROR) (?P<name>\S+(?:::\S+)*(?:\[[^\]\n]*\])?)(?: - (?P<why>.*))?$",
        r"^(?:FAIL|ERROR): (?P<name>\w+ \([\w.]+\))",
        r"^\s*--- FAIL: (?P<name>\S+)",
        r"^test (?P<name>\S+)(?: - .*)? \.\.\. FAILED",
        r"^\s+● (?P<name>(?!Test suite failed|Console).+)$",
        r"^ FAIL  (?P<name>.+ > .+)$",
        r"^rspec (?P<name>\S+:\d+) #",
        r"^\d+\) (?P<name>[\w\\]+::\w+.*)$",
        r"^\s+Failed (?P<name>[\w.]+(?:\(.*\))?) \[",
        r"^\[ERROR\]\s+(?P<name>[\w.$]+(?:[:.]\w+)*:\d+)\b",
        r"^\s+(?P<name>[\w.$]+ > .+) FAILED$",
        r"^not ok \d+ (?:- )?(?P<name>.+)$",
        r"^\s+\d+ - (?P<name>\S+) \((?:Failed|Timeout|SEGFAULT|Not Run)",
    )
)


def failed_tests(output: str) -> list[str]:
    """The names of the tests that failed, without repetitions."""

    found: dict[str, None] = {}
    for pattern in _FAILED_TEST:
        for match in pattern.finditer(output):
            name = " ".join(match["name"].split())
            why = match.groupdict().get("why")
            found.setdefault(f"{name}: {why}" if why else name)
    return list(found)


__all__ = [
    "COMMANDS",
    "Cause",
    "ECHO",
    "Edit",
    "Evidence",
    "HOME_PATH",
    "Repair",
    "absent_file",
    "case_edits",
    "diagnose",
    "essence",
    "failed_tests",
    "literal_use",
    "missing_folder",
    "own_path",
    "variable_use",
]
