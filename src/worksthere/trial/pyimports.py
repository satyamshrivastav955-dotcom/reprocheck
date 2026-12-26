"""Which modules does a Python project import, and where do they come from?

The files are parsed, never run.  Imports that a program can live without, inside
``try`` or ``if TYPE_CHECKING``, are ignored.
"""

from __future__ import annotations

import ast
import re
import sys
import warnings
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Final, NamedTuple

from .notebooks import PROVIDED, python
from .tree import Folder

_MAX_FILES: Final[int] = 3000
# Standard modules that newer Python versions no longer have, or not on every system.
_FORMER_STANDARD: Final[frozenset[str]] = frozenset(
    """aifc asynchat asyncore audioop binhex cgi cgitb chunk crypt distutils imghdr imp
    lib2to3 mailcap msilib nis nntplib ossaudiodev parser pipes smtpd sndhdr spwd sunau
    symbol telnetlib uu xdrlib formatter macpath asyncio dummy_threading _bootlocale""".split()
)
STANDARD: Final[frozenset[str]] = frozenset(sys.stdlib_module_names) | _FORMER_STANDARD
IGNORED_FOLDERS: Final = re.compile(
    r"(?:^|/)(?:docs?|examples?|samples?|benchmarks?|templates?|cookiecutter\S*|\{\{.*|"
    r"fixtures?|testdata|test_data|third_party|vendor|_vendor|external|extern|scripts?|tools?|"
    r"node_modules|site-packages|migrations|\.\w+)/"
)
# Never the project's own code, even when there is nothing else.
_FOREIGN: Final = re.compile(
    r"(?:^|/)(?:third_party|_?vendor|node_modules|site-packages|\{\{.*|\.\w+)/"
)

# Import names that differ from the name used with pip.
PACKAGE_NAMES: Final[dict[str, str]] = {
    "absl": "absl-py",
    "airflow": "apache-airflow",
    "allauth": "django-allauth",
    "analogio": "Adafruit-Blinka",
    "antlr4": "antlr4-python3-runtime",
    "apiclient": "google-api-python-client",
    "attr": "attrs",
    "azure": "azure-core",
    "barcode": "python-barcode",
    "binance": "python-binance",
    "Bio": "biopython",
    "board": "Adafruit-Blinka",
    "brownie": "eth-brownie",
    "bs4": "beautifulsoup4",
    "bson": "pymongo",
    "busio": "Adafruit-Blinka",
    "cairo": "pycairo",
    "can": "python-can",
    "cassandra": "cassandra-driver",
    "ckeditor": "django-ckeditor",
    "cloudinary_storage": "django-cloudinary-storage",
    "clr": "pythonnet",
    "community": "python-louvain",
    "consul": "python-consul",
    "corsheaders": "django-cors-headers",
    "cpuinfo": "py-cpuinfo",
    "crispy_forms": "django-crispy-forms",
    "Crypto": "pycryptodome",
    "Cryptodome": "pycryptodomex",
    "cv2": "opencv-python",
    "dateutil": "python-dateutil",
    "debug_toolbar": "django-debug-toolbar",
    "decouple": "python-decouple",
    "digitalio": "Adafruit-Blinka",
    "discord": "discord.py",
    "django_filters": "django-filter",
    "dns": "dnspython",
    "docx": "python-docx",
    "dotenv": "python-dotenv",
    "engineio": "python-engineio",
    "environ": "django-environ",
    "factory": "factory-boy",
    "faiss": "faiss-cpu",
    "ffmpeg": "ffmpeg-python",
    "fitz": "PyMuPDF",
    "flask_cors": "Flask-Cors",
    "flask_login": "Flask-Login",
    "flask_migrate": "Flask-Migrate",
    "flask_sqlalchemy": "Flask-SQLAlchemy",
    "flask_wtf": "Flask-WTF",
    "gflags": "python-gflags",
    "dbus": "dbus-python",
    "gi": "PyGObject",
    "pyflink": "apache-flink",
    "git": "GitPython",
    "github": "PyGithub",
    "googleapiclient": "google-api-python-client",
    "gridfs": "pymongo",
    "grpc": "grpcio",
    "guardian": "django-guardian",
    "hydra": "hydra-core",
    "imblearn": "imbalanced-learn",
    "impala": "impyla",
    "import_export": "django-import-export",
    "IPython": "ipython",
    "jks": "pyjks",
    "jnius": "pyjnius",
    "jose": "python-jose",
    "jwt": "PyJWT",
    "kafka": "kafka-python",
    "ldap": "python-ldap",
    "Levenshtein": "python-Levenshtein",
    "llama_index": "llama-index",
    "magic": "python-magic",
    "markdown": "Markdown",
    "memcache": "python-memcached",
    "mpl_toolkits": "matplotlib",
    "mptt": "django-mptt",
    "multipart": "python-multipart",
    "mysql": "mysql-connector-python",
    "MySQLdb": "mysqlclient",
    "nacl": "PyNaCl",
    "nmap": "python-nmap",
    "OpenGL": "PyOpenGL",
    "OpenSSL": "pyOpenSSL",
    "osgeo": "GDAL",
    "paho": "paho-mqtt",
    "phonenumber_field": "django-phonenumber-field",
    "PIL": "Pillow",
    "pkg_resources": "setuptools",
    "pptx": "python-pptx",
    "psycopg2": "psycopg2-binary",
    "pydantic_settings": "pydantic-settings",
    "pylab": "matplotlib",
    "pymysql": "PyMySQL",
    "pynvml": "nvidia-ml-py",
    "pythonjsonlogger": "python-json-logger",
    "pyVim": "pyvmomi",
    "pyVmomi": "pyvmomi",
    "pywt": "PyWavelets",
    "rapidjson": "python-rapidjson",
    "rest_framework": "djangorestframework",
    "rest_framework_simplejwt": "djangorestframework-simplejwt",
    "RPi": "RPi.GPIO",
    "ruamel": "ruamel.yaml",
    "sentence_transformers": "sentence-transformers",
    "serial": "pyserial",
    "skfuzzy": "scikit-fuzzy",
    "skimage": "scikit-image",
    "sklearn": "scikit-learn",
    "skopt": "scikit-optimize",
    "skvideo": "scikit-video",
    "slugify": "python-slugify",
    "snappy": "python-snappy",
    "snowflake": "snowflake-connector-python",
    "socketio": "python-socketio",
    "solcx": "py-solc-x",
    "speech_recognition": "SpeechRecognition",
    "sqlalchemy": "SQLAlchemy",
    "stdnum": "python-stdnum",
    "storages": "django-storages",
    "strawberry": "strawberry-graphql",
    "surprise": "scikit-surprise",
    "tabula": "tabula-py",
    "taggit": "django-taggit",
    "talib": "TA-Lib",
    "tavily": "tavily-python",
    "telebot": "pyTelegramBotAPI",
    "telegram": "python-telegram-bot",
    "tinymce": "django-tinymce",
    "tlz": "toolz",
    "umap": "umap-learn",
    "usb": "pyusb",
    "vlc": "python-vlc",
    "vtkmodules": "vtk",
    "websocket": "websocket-client",
    "webview": "pywebview",
    "werkzeug": "Werkzeug",
    "whisper": "openai-whisper",
    "widget_tweaks": "django-widget-tweaks",
    "wx": "wxPython",
    "Xlib": "python-xlib",
    "yaml": "PyYAML",
    "yara": "yara-python",
    "zmq": "pyzmq",
    "azure.storage": "azure-storage-blob",
    "google.auth": "google-auth",
    "google.oauth2": "google-auth",
    "google.protobuf": "protobuf",
    "ruamel.yaml": "ruamel.yaml",
}
# Many packages share these names; the next part says which one is meant.
_SHARED: Final[frozenset[str]] = frozenset(
    "google azure ruamel zope sphinxcontrib backports jaraco opentelemetry".split()
)
_CODE_SUFFIXES: Final = (".py", ".pyx", ".pyi", ".so", ".pyd", ".c", ".cpp", ".rs", ".proto")
# Modules that no package provides: they exist only where another program or device has them.
HOSTS: Final[dict[str, str]] = {
    module: host
    for host, modules in {
        "Blender": "bpy bmesh mathutils bge bpy_extras gpu_extras bl_ui addon_utils bl_operators "
        "rna_prop_ui bpy_types blf",
        "Maya": "maya",
        "Houdini": "hou",
        "Nuke": "nuke",
        "Cinema 4D": "c4d",
        "3ds Max": "pymxs MaxPlus",
        "Fusion 360": "adsk",
        "Unreal Engine": "unreal",
        "FreeCAD": "FreeCAD FreeCADGui",
        "Rhino": "rhinoscriptsyntax scriptcontext",
        "QGIS": "qgis",
        "ArcGIS": "arcpy",
        "GIMP": "gimpfu",
        "OBS Studio": "obspython",
        "Kodi": "xbmc xbmcgui xbmcaddon xbmcplugin xbmcvfs",
        "Sublime Text": "sublime sublime_plugin",
        "Vim": "vim",
        "GDB": "gdb",
        "LLDB": "lldb",
        "IDA": "idaapi idautils idc",
        "Ghidra": "ghidra",
        "Binary Ninja": "binaryninja",
        "Burp Suite": "burp",
        "SageMath": "sage",
        "Ren'Py": "renpy",
        "ComfyUI": "comfy folder_paths",
        "Odoo": "odoo openerp",
        "Frappe": "frappe erpnext",
        "AWS Glue": "awsglue",
        "Isaac": "isaacgym omni",
        "Jython": "java javax",
        "MicroPython": "machine micropython utime uos usocket uasyncio pyb esp32 rp2 microbit",
        "ROS": "rospy rclpy roslib rosbag std_msgs geometry_msgs sensor_msgs nav_msgs "
        "visualization_msgs cv_bridge tf2_ros launch_ros ament_index_python moveit_commander",
        "macOS": "AppKit Foundation Cocoa Quartz objc CoreFoundation ScriptingBridge",
    }.items()
    for module in modules.split()
}
# Names that Blender uses too, but that may just as well be something else.
_ALSO_BLENDER: Final[frozenset[str]] = frozenset(
    "gpu aud cycles idprop freestyle nodeitems_utils".split()
)
# What every installation of ComfyUI brings along.
_WITH_COMFY: Final[frozenset[str]] = frozenset(
    """torch torchvision torchaudio torchsde numpy einops transformers tokenizers sentencepiece
    safetensors aiohttp yarl yaml PIL scipy tqdm psutil kornia spandrel av requests pydantic
    huggingface_hub""".split()
)
# The same for extensions of the Stable Diffusion web UI.  Its own code is a folder "modules".
_WEB_UI: Final[frozenset[str]] = frozenset(
    "shared scripts script_callbacks sd_models sd_hijack processing devices paths".split()
)
_WITH_WEB_UI: Final[frozenset[str]] = frozenset(
    """torch torchvision numpy einops transformers safetensors PIL scipy tqdm psutil kornia yaml
    requests pydantic huggingface_hub accelerate fastapi gradio git skimage tomesd omegaconf
    open_clip pytorch_lightning torchdiffeq torchsde diskcache cv2""".split()
)
# Files that only a tool of the project's developers reads, with modules of its own.
_FOR_TOOLS: Final = re.compile(r"(?:^|/)(?:setup|noxfile|conftest)\.py$")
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

    # The name that identifies a package -> first place that imports it.
    outside: dict[str, Use] = field(default_factory=dict)
    # Every (module, name) from outside; "import module" has no name.
    lines: dict[tuple[str, str], Use] = field(default_factory=dict)
    # Modules of another program, see HOSTS.
    hosted: dict[str, Use] = field(default_factory=dict)
    standard: set[str] = field(default_factory=set)
    # Python files that were read.
    files: int = 0

    def statements(self, roots: Iterable[str]) -> list[str]:
        """The import lines that need these packages, one for each module."""

        wanted = set(roots)
        modules: dict[str, list[str]] = {}
        for module, name in self.lines:
            if root_of(module) in wanted or root_of(f"{module}.{name}") in wanted:
                modules.setdefault(module, []).append(name)
        found = []
        for module, names in sorted(modules.items()):
            plain = sorted(name for name in names if name not in {"", "*"})
            if "*" in names:
                found.append(f"from {module} import *")
            if plain:
                found.append(f"from {module} import {', '.join(plain)}")
            elif "*" not in names:
                found.append(f"import {module}")
        return found

    def use(self, module: str, name: str = "") -> Use | None:
        """Where the project imports a name, a module or anything below it."""

        exact = self.lines.get((module, name)) or self.lines.get((module, ""))
        if exact is not None or name:
            return exact or self.use(module)
        inside = (use for (item, _), use in self.lines.items() if item == module)
        below = (use for (item, _), use in self.lines.items() if item.startswith(f"{module}."))
        return next(inside, None) or next(below, None) or self.outside.get(root_of(module))


class Imported(NamedTuple):
    """One import line that runs when a file is loaded."""

    module: str
    line: int
    # Dots in front of the name, as in "from .. import x".
    level: int = 0
    names: tuple[str, ...] = ()


def host_of(module: str) -> str:
    """The program that brings a module along, for one of ``Imports.hosted``."""

    # "modules" is too common a name to stand in HOSTS.
    return "the Stable Diffusion web UI" if module == "modules" else HOSTS.get(module, "Blender")


def root_of(module: str) -> str:
    """The part of a module's name that says which package it belongs to."""

    parts = module.split(".")
    if parts[0] not in _SHARED:
        return parts[0]
    return ".".join(parts[: 3 if parts[:2] == ["google", "cloud"] else 2])


def package_for(module: str) -> str:
    """The name to install for an imported module."""

    return PACKAGE_NAMES.get(module, re.sub(r"[_.]", "-", module))


def normalized(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def provides(package: str, module: str) -> bool:
    """Whether a package is the one with this module, as far as their names tell."""

    name = normalized(re.split(r"[\[<>=!~;@ ]", package, maxsplit=1)[0])
    if "://" in package:
        name = normalized(re.sub(r"\.git$", "", package.split("@")[0].rstrip("/")).split("/")[-1])
    module = root_of(module)
    wanted = {normalized(package_for(module)), normalized(module)}
    if name in wanted or any(name.startswith(f"{one}-") for one in wanted):
        return True
    top = normalized(module.split(".", 1)[0])
    if top == "cv2":
        return name.startswith("opencv-")
    # "python-telegram-bot" has the module telegram, and "pyserial" the module serial.
    return len(top) > 3 and (top in name.split("-") or name.removeprefix("py") == top)


# Programs that come with a package.  The others have the name of their package.
_PROGRAM_PACKAGES: Final[dict[str, str]] = {
    "ansible-playbook": "ansible",
    "cythonize": "cython",
    "dbt": "dbt-core",
    "django-admin": "django",
    "fastapi": "fastapi[standard]",
    "http": "httpie",
    "inv": "invoke",
    "ipython3": "ipython",
    "jupyter-lab": "jupyterlab",
    "jupyter-notebook": "notebook",
    "py.test": "pytest",
    "pyproject-build": "build",
    "pyuic5": "PyQt5",
    "robot": "robotframework",
    "sphinx-build": "sphinx",
    "tensorboard": "tensorboard",
    "waitress-serve": "waitress",
}
_PROGRAMS: Final[frozenset[str]] = frozenset(
    """alembic ansible bandit behave black celery chainlit cookiecutter coverage cython daphne dvc
    flake8 flask flower gradio gunicorn hatch huey hypercorn invoke ipython isort jupyter jupytext
    kedro litestar locust manim maturin mkdocs mlflow mypy nodeenv nox panel papermill pdm pipenv
    poetry pre-commit prefect pylint pyinstaller pytest rasa reflex rq ruff scrapy snakemake solara
    streamlit supervisord tox twine uvicorn voila yamllint youtube-dl yt-dlp""".split()
)


def package_of_program(name: str) -> str | None:
    """The package on PyPI that brings a program, when it is a known one."""

    return _PROGRAM_PACKAGES.get(name) or (name if name in _PROGRAMS else None)


class _Finder(ast.NodeVisitor):
    def __init__(self) -> None:
        self.found: list[Imported] = []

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
            self.found.append(Imported(alias.name, node.lineno))

    def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
        names = tuple(alias.name for alias in node.names)
        self.found.append(Imported(node.module or "", node.lineno, node.level, names))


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


def imports_of(source: str) -> list[Imported]:
    """Every import that runs when a file is loaded."""

    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        module = ast.parse(source)
    finder = _Finder()
    finder.visit(module)
    return finder.found


def python_files(folder: Folder, *, everything: bool = False) -> list[str]:
    """The project's own Python files, without examples and generated code."""

    files = folder.match("*.py")
    kept = [path for path in files if everything or not IGNORED_FOLDERS.search(path)]
    # Some projects consist of nothing but scripts or examples.
    kept = kept or [path for path in files if not _FOREIGN.search(path)]
    return kept[:_MAX_FILES]


def scan(folder: Folder, notebooks: Iterable[str] = ()) -> Imports:
    """Sort every imported module into standard, local or outside."""

    result = Imports()
    local = _own_modules(folder)

    def add(path: str, code: str, before: int = 0) -> None:
        try:
            found = imports_of(code)
        except (SyntaxError, ValueError, RecursionError):
            return
        for item in found:
            top, use = item.module.split(".", 1)[0], Use(path, before + item.line)
            if item.level or top in local:
                continue
            if top in STANDARD:
                result.standard.add(top)
            elif top in HOSTS:
                result.hosted.setdefault(top, use)
            elif not _FOR_TOOLS.search(path):
                for name in item.names or ("",):
                    # "from google.cloud import storage" names the package only at the end.
                    shared = item.module in _SHARED or item.module == "google.cloud"
                    root = root_of(f"{item.module}.{name}" if shared and name else item.module)
                    result.outside.setdefault(root, use)
                    result.lines.setdefault((item.module, name), use)

    for path in python_files(folder):
        text = folder.text(path)
        if text is not None:
            result.files += 1
            add(path, text)
    for path in notebooks:
        notebook = folder.tree.notebook(folder.full(path))
        before = 0
        for cell in notebook.cells if notebook is not None else ():
            # One cell that is not valid must not hide the imports of the others.
            add(path, python(cell), before)
            before += cell.count("\n") + 1
    for name in PROVIDED & set(result.outside):
        if result.outside[name].file.endswith(".ipynb"):
            del result.outside[name]
    plugin = next((path for path in python_files(folder) if _comfy_plugin(folder, path)), None)
    if plugin is not None:
        # ComfyUI loads it into its own environment, which has these packages.
        result.hosted.setdefault("comfy", Use(plugin, 1))
        for name in _WITH_COMFY & set(result.outside):
            del result.outside[name]
    if "modules" in result.outside and any(
        name in _WEB_UI if module == "modules" else module.removeprefix("modules.") in _WEB_UI
        for module, name in result.lines
        if module.split(".", 1)[0] == "modules"
    ):
        result.hosted["modules"] = result.outside.pop("modules")
        for name in _WITH_WEB_UI & set(result.outside):
            del result.outside[name]
    if "bpy" in result.hosted:
        # Blender's own Python has these two.
        for name in {"numpy", "requests"} & set(result.outside):
            del result.outside[name]
        for name in _ALSO_BLENDER & set(result.outside):
            result.hosted[name] = result.outside.pop(name)
    return result


def _comfy_plugin(folder: Folder, path: str) -> bool:
    return path.endswith("__init__.py") and "NODE_CLASS_MAPPINGS" in (folder.text(path) or "")


def _own_modules(folder: Folder) -> set[str]:
    """Names that the project's own files and folders provide."""

    names: set[str] = set()
    for path in folder.files:
        head, _, name = path.rpartition("/")
        if name.endswith(_CODE_SUFFIXES):
            names |= {part for part in head.split("/") if part.isidentifier()}
            names.add(name.split(".", 1)[0])
    return names


__all__ = [
    "DISPLAY_MODULES",
    "HOSTS",
    "IGNORED_FOLDERS",
    "Imported",
    "Imports",
    "PACKAGE_NAMES",
    "STANDARD",
    "Use",
    "host_of",
    "imports_of",
    "normalized",
    "package_for",
    "package_of_program",
    "provides",
    "python_files",
    "root_of",
    "scan",
]
