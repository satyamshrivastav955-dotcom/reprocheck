"""Which modules does a Python project import, and where do they come from?

The files are parsed, never run.  Imports that a program can live without, inside
``try`` or ``if TYPE_CHECKING``, are ignored.
"""

from __future__ import annotations

import ast
import json
import posixpath
import re
import sys
import warnings
from dataclasses import dataclass, field
from typing import Final

from .tree import Folder

_MAX_FILES: Final[int] = 3000
# Standard modules that newer Python versions no longer have, or not on every system.
_FORMER_STANDARD: Final[frozenset[str]] = frozenset(
    """aifc asynchat asyncore audioop binhex cgi cgitb chunk crypt distutils imghdr imp
    lib2to3 mailcap msilib nis nntplib ossaudiodev parser pipes smtpd sndhdr spwd sunau
    symbol telnetlib uu xdrlib formatter macpath asyncio dummy_threading _bootlocale""".split()
)
STANDARD: Final[frozenset[str]] = frozenset(sys.stdlib_module_names) | _FORMER_STANDARD
_IGNORED_FOLDERS: Final = re.compile(
    r"(?:^|/)(?:docs?|examples?|samples?|benchmarks?|templates?|cookiecutter\S*|\{\{.*|"
    r"fixtures?|testdata|test_data|third_party|vendor|_vendor|external|extern|scripts?|tools?|"
    r"node_modules|site-packages|migrations|\.\w+)/"
)

# Import names that differ from the name used with pip.
PACKAGE_NAMES: Final[dict[str, str]] = {
    "attr": "attrs",
    "azure": "azure-core",
    "bs4": "beautifulsoup4",
    "Crypto": "pycryptodome",
    "Cryptodome": "pycryptodomex",
    "cv2": "opencv-python",
    "dateutil": "python-dateutil",
    "decouple": "python-decouple",
    "discord": "discord.py",
    "docx": "python-docx",
    "dotenv": "python-dotenv",
    "environ": "django-environ",
    "faiss": "faiss-cpu",
    "fitz": "PyMuPDF",
    "flask_cors": "Flask-Cors",
    "flask_login": "Flask-Login",
    "flask_migrate": "Flask-Migrate",
    "flask_sqlalchemy": "Flask-SQLAlchemy",
    "flask_wtf": "Flask-WTF",
    "git": "GitPython",
    "github": "PyGithub",
    "gi": "PyGObject",
    "googleapiclient": "google-api-python-client",
    "grpc": "grpcio",
    "IPython": "ipython",
    "jose": "python-jose",
    "jwt": "PyJWT",
    "kafka": "kafka-python",
    "ldap": "python-ldap",
    "llama_index": "llama-index",
    "Levenshtein": "python-Levenshtein",
    "magic": "python-magic",
    "markdown": "Markdown",
    "mpl_toolkits": "matplotlib",
    "multipart": "python-multipart",
    "MySQLdb": "mysqlclient",
    "nacl": "PyNaCl",
    "OpenGL": "PyOpenGL",
    "OpenSSL": "pyOpenSSL",
    "paho": "paho-mqtt",
    "PIL": "Pillow",
    "pkg_resources": "setuptools",
    "pptx": "python-pptx",
    "psycopg2": "psycopg2-binary",
    "pydantic_settings": "pydantic-settings",
    "pymysql": "PyMySQL",
    "rest_framework": "djangorestframework",
    "corsheaders": "django-cors-headers",
    "debug_toolbar": "django-debug-toolbar",
    "crispy_forms": "django-crispy-forms",
    "ruamel": "ruamel.yaml",
    "serial": "pyserial",
    "sentence_transformers": "sentence-transformers",
    "skimage": "scikit-image",
    "sklearn": "scikit-learn",
    "slugify": "python-slugify",
    "socketio": "python-socketio",
    "engineio": "python-engineio",
    "speech_recognition": "SpeechRecognition",
    "sqlalchemy": "SQLAlchemy",
    "telegram": "python-telegram-bot",
    "telebot": "pyTelegramBotAPI",
    "usb": "pyusb",
    "vlc": "python-vlc",
    "webview": "pywebview",
    "websocket": "websocket-client",
    "werkzeug": "Werkzeug",
    "whisper": "openai-whisper",
    "wx": "wxPython",
    "Xlib": "python-xlib",
    "yaml": "PyYAML",
    "zmq": "pyzmq",
}
_CODE_SUFFIXES: Final = (".py", ".pyx", ".pyi", ".so", ".pyd", ".c", ".cpp", ".rs", ".proto")
# Programs with a window cannot be started without a screen.
DISPLAY_MODULES: Final[frozenset[str]] = frozenset(
    """tkinter turtle customtkinter pygame PyQt5 PyQt6 PySide2 PySide6 wx kivy pyglet arcade
    pyautogui pynput OpenGL ursina gi webview""".split()
)


@dataclass(frozen=True)
class Use:
    """Where a module is imported."""

    file: str
    line: int


@dataclass
class Imports:
    """The modules a project needs from somewhere."""

    # Top-level module name -> first place that imports it.
    outside: dict[str, Use] = field(default_factory=dict)
    standard: set[str] = field(default_factory=set)
    local: set[str] = field(default_factory=set)
    # Local names, written like files, that nothing in the project provides.
    broken: dict[str, Use] = field(default_factory=dict)
    # Files that are not valid Python for this tool's own version.
    unreadable: dict[str, Use] = field(default_factory=dict)
    errors: dict[str, str] = field(default_factory=dict)
    files: int = 0


def package_for(module: str) -> str:
    """The name to install for an imported module."""

    return PACKAGE_NAMES.get(module, module.replace("_", "-") if "_" in module else module)


def normalized(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def notebook_code(text: str) -> str:
    """The Python code of a notebook, without shell and magic lines."""

    try:
        cells = json.loads(text).get("cells", [])
    except (ValueError, AttributeError):
        return ""
    parts = []
    for cell in cells if isinstance(cells, list) else ():
        if not isinstance(cell, dict) or cell.get("cell_type") != "code":
            continue
        source = cell.get("source", "")
        source = "".join(source) if isinstance(source, list) else str(source)
        if source.lstrip().startswith("%%"):
            continue
        parts.append(re.sub(r"^(\s*)[%!?].*$", r"\1pass", source, flags=re.MULTILINE))
    return "\n".join(parts)


def notebook_installs(text: str) -> set[str]:
    """Packages a notebook installs itself with ``!pip install``."""

    found = set()
    for match in re.finditer(r"[%!]\s*(?:pip3?|conda)\s+install\s+([^\\\"\n]+)", text):
        found |= {normalized(re.split(r"[\[<>=!~ ;]", name)[0]) for name in match[1].split()}
    return found


class _Finder(ast.NodeVisitor):
    def __init__(self) -> None:
        self.found: list[tuple[str, int, int]] = []

    def visit_Try(self, node: ast.Try) -> None:
        # "try: import x / except ImportError" says the program can do without x.
        for statement in (*node.orelse, *node.finalbody):
            self.visit(statement)
        if not _handles_import_error(node):
            for statement in node.body:
                self.visit(statement)

    visit_TryStar = visit_Try  # type: ignore[assignment]  # noqa: N815

    def visit_If(self, node: ast.If) -> None:
        # Conditional imports depend on the system or the version.
        if _is_main_guard(node.test):
            self.generic_visit(node)

    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
        # Imports inside functions run later, if at all.
        return

    visit_AsyncFunctionDef = visit_FunctionDef  # type: ignore[assignment]  # noqa: N815

    def visit_Import(self, node: ast.Import) -> None:
        for alias in node.names:
            self.found.append((alias.name, node.lineno, 0))

    def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
        self.found.append((node.module or "", node.lineno, node.level))


def _handles_import_error(node: ast.Try) -> bool:
    names = {
        name.id
        for handler in node.handlers
        for name in ast.walk(handler.type or ast.Name("Exception"))
        if isinstance(name, ast.Name)
    }
    return bool(names & {"ImportError", "ModuleNotFoundError", "Exception", "BaseException"})


def _is_main_guard(test: ast.expr) -> bool:
    return isinstance(test, ast.Compare) and any(
        isinstance(node, ast.Name) and node.id == "__name__" for node in ast.walk(test)
    )


def imports_of(source: str) -> list[tuple[str, int, int]]:
    """``(module, line, level)`` of every import that runs when a file is loaded."""

    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        module = ast.parse(source)
    finder = _Finder()
    finder.visit(module)
    return finder.found


def python_files(folder: Folder, *, everything: bool = False) -> list[str]:
    """The project's own Python files, without examples and generated code."""

    files = folder.match("*.py")
    kept = [path for path in files if everything or not _IGNORED_FOLDERS.search(path)]
    return kept[:_MAX_FILES]


def scan(folder: Folder, *, notebooks: bool = False) -> Imports:
    """Sort every imported module into standard, local, outside or broken."""

    result = Imports()
    files = python_files(folder)
    index = _Index(folder)
    if notebooks:
        files += [path for path in folder.match("*.ipynb") if not _IGNORED_FOLDERS.search(path)]
    for path in files:
        text = folder.text(path)
        if text is None:
            continue
        if path.endswith(".ipynb"):
            text = notebook_code(text)
        try:
            found = imports_of(text)
        except (SyntaxError, ValueError, RecursionError) as error:
            line = getattr(error, "lineno", None) or 1
            result.unreadable[path] = Use(path, line)
            result.errors[path] = str(getattr(error, "msg", error))
            continue
        result.files += 1
        for module, line, level in found:
            use = Use(path, line)
            if level:
                missing = index.missing_relative(path, module, level)
                if missing:
                    result.broken.setdefault(missing, use)
                continue
            top = module.split(".", 1)[0]
            if top in index.names:
                result.local.add(top)
                missing = index.missing_inside(module)
                if missing:
                    result.broken.setdefault(missing, use)
            elif top in STANDARD:
                result.standard.add(top)
            else:
                result.outside.setdefault(top, use)
    return result


class _Index:
    """What the project's own files provide, looked up by name without extension."""

    def __init__(self, folder: Folder) -> None:
        self.folder = folder
        self.names: set[str] = set()
        self.stems: set[str] = set()
        for path in folder.files:
            head, _, name = path.rpartition("/")
            stem = name.split(".", 1)[0]
            self.stems.add(f"{head}/{stem}" if head else stem)
            if name.endswith(_CODE_SUFFIXES):
                self.names |= {part for part in head.split("/") if part.isidentifier()}
                self.names.add(stem)

    def provides(self, target: str) -> bool:
        return target in self.stems or self.folder.has(target)

    def missing_relative(self, path: str, module: str, level: int) -> str | None:
        """The file a relative import needs, when the project has nothing there."""

        base = posixpath.dirname(path)
        for _ in range(level - 1):
            if not base:
                return None
            base = posixpath.dirname(base)
        if not module:
            return None
        target = posixpath.join(base, module.split(".", 1)[0])
        return None if self.provides(target) else target + ".py"

    def missing_inside(self, module: str) -> str | None:
        """The file ``package.module`` needs, when only the package itself exists."""

        parts = module.split(".")
        if len(parts) < 2:
            return None
        for root in ("", "src/"):
            init = self.folder.text(f"{root}{parts[0]}/__init__.py")
            if init is None:
                continue
            target = f"{root}{parts[0]}/{parts[1]}"
            if self.provides(target) or re.search(rf"\b{re.escape(parts[1])}\b|__path__", init):
                return None
            return target + ".py"
        return None


__all__ = [
    "DISPLAY_MODULES",
    "Imports",
    "PACKAGE_NAMES",
    "STANDARD",
    "Use",
    "imports_of",
    "normalized",
    "notebook_code",
    "notebook_installs",
    "package_for",
    "python_files",
    "scan",
]
