"""Packages that are installed, but are no longer what the code was written for."""

from __future__ import annotations

import posixpath
import re
from typing import Final, NamedTuple

from .. import versions
from .causes import Cause, Evidence, Repair
from .languages.node import dependencies
from .languages.python import Project
from .missing import relative
from .packages import python_edits, python_fix, python_repair
from .pyimports import HOSTS, PACKAGE_NAMES, STANDARD, normalized, package_for, root_of


class Drift(NamedTuple):
    """A change of one package that broke many projects."""

    # What the output shows, the versions before the change, and what happened.
    pattern: str
    wanted: str
    story: str
    # The newest Python with a ready package of such a version; 0 for every Python.
    python: int = 0


_OBJECT: Final = r"'(?:DataFrame|Series)' object has no attribute"
_DRIFT: Final[tuple[Drift, ...]] = (
    # Numbers and tables
    Drift(
        r"module 'numpy' has no attribute '(?:float|int|bool|object|str|complex)'",
        "numpy<1.24",
        "NumPy 1.24 removed names such as np.float.",
        11,
    ),
    Drift(
        r"compiled using NumPy 1\.x cannot be run in|numpy\.dtype size changed|"
        r"numpy\.core\.multiarray failed to import",
        "numpy<2",
        "NumPy 2 does not work with packages made for NumPy 1.",
        12,
    ),
    Drift(
        r"was removed in the NumPy 2\.0 release|module 'numpy' has no attribute '(?:bool8|trapz|"
        r"in1d|product|cumproduct|sometrue|alltrue|row_stack|msort|asfarray|find_common_type|"
        r"cast|source|safe_eval|asscalar|alen|typeDict)'",
        "numpy<2",
        "NumPy 2 removed names that the project still uses.",
        12,
    ),
    Drift(
        rf"{_OBJECT} '(?:append|iteritems|ix|mad|lookup)'|read_(?:csv|table)\(\) got an "
        r"unexpected keyword argument '(?:error_bad_lines|warn_bad_lines|squeeze|prefix|"
        r"mangle_dupe_cols)'",
        "pandas<2",
        "pandas 2 removed functions that the project still uses.",
        11,
    ),
    Drift(
        rf"{_OBJECT} '(?:applymap|swapaxes|backfill|pad)'|"
        r"fillna\(\) got an unexpected keyword argument 'method'|"
        r"read_(?:csv|table)\(\) got an unexpected keyword argument '(?:delim_whitespace|"
        r"date_parser|infer_datetime_format|keep_date_col|verbose)'|"
        r"'\w+' is no longer supported for offsets",
        "pandas<3",
        "pandas 3 removed functions that the project still uses.",
    ),
    Drift(
        r"No module named 'sklearn\.externals|cannot import name '\w+' from 'sklearn\.externals",
        "scikit-learn<0.23",
        "scikit-learn 0.23 removed sklearn.externals.",
        8,
    ),
    Drift(
        r"`load_boston` has been removed from scikit-learn|'get_feature_names'\. Did you mean|"
        r"object has no attribute 'get_feature_names'|cannot import name '(?:load_boston|"
        r"plot_(?:confusion_matrix|roc_curve|precision_recall_curve))' from 'sklearn",
        "scikit-learn<1.2",
        "scikit-learn 1.2 removed functions that the project still uses.",
        11,
    ),
    Drift(
        r"OneHotEncoder\.__init__\(\) got an unexpected keyword argument 'sparse'",
        "scikit-learn<1.4",
        "scikit-learn 1.4 removed an option that the project still uses.",
        12,
    ),
    Drift(
        r"cannot import name '(?:simps|trapz|cumtrapz)' from 'scipy\.integrate|"
        r"cannot import name '(?:triu|tril|tri)' from 'scipy\.linalg|"
        r"cannot import name '(?:gaussian|hann|hamming|blackman|triang|boxcar)' from "
        r"'scipy\.signal|No module named 'scipy\.misc'|cannot import name '\w+' from "
        r"'scipy\.misc'",
        "scipy<1.12",
        "Newer versions of SciPy no longer have functions that the project uses.",
        12,
    ),
    Drift(
        r"module 'networkx' has no attribute '(?:from_numpy_matrix|to_numpy_matrix|info|"
        r"read_gpickle|write_gpickle|from_scipy_sparse_matrix|to_scipy_sparse_matrix)'",
        "networkx<3",
        "NetworkX 3 removed functions that the project still uses.",
    ),
    Drift(
        r"'seaborn[\w-]*' (?:is )?not (?:a valid package style|found in the style library)",
        "matplotlib<3.8",
        "Matplotlib 3.8 renamed the styles whose names start with seaborn.",
        12,
    ),
    Drift(
        r"module 'matplotlib\.cm' has no attribute 'get_cmap'",
        "matplotlib<3.9",
        "Matplotlib 3.9 removed cm.get_cmap.",
        12,
    ),
    # Pictures and films
    Drift(
        r"module 'PIL\.Image' has no attribute '(?:ANTIALIAS|LINEAR|CUBIC)'|"
        r"'ImageDraw' object has no attribute '(?:textsize|multiline_textsize)'|"
        r"'(?:FreeType|Image)Font' object has no attribute '(?:getsize|getoffset)\w*'",
        "pillow<10",
        "Pillow 10 removed names such as Image.ANTIALIAS and textsize.",
        11,
    ),
    Drift(
        r"No module named 'moviepy\.editor'",
        "moviepy<2",
        "moviepy 2 has no moviepy.editor.",
        12,
    ),
    # Machine learning
    Drift(
        r"module 'tensorflow' has no attribute '(?:placeholder|Session|ConfigProto|app|flags|"
        r"get_default_graph|reset_default_graph|global_variables_initializer|variable_scope)'|"
        r"No module named 'tensorflow\.(?:contrib|examples)",
        "tensorflow<2",
        "The code is written for TensorFlow 1.",
        7,
    ),
    Drift(
        r"You tried to access openai\.\w+, but this is no longer supported|"
        r"module 'openai' has no attribute 'error'",
        "openai<1",
        "openai 1.0 works differently from the version this project was written for.",
    ),
    Drift(
        r"No module named 'langchain\.(?:chains|prompts|llms|memory|text_splitter|chat_models|"
        r"vectorstores|embeddings|document_loaders|schema|callbacks|output_parsers|docstore|"
        r"retrievers|utilities)|cannot import name '\w+' from 'langchain'",
        "langchain<1",
        "LangChain 1.0 moved most of its modules to other packages.",
    ),
    Drift(
        r"No module named 'mcp\.server\.fastmcp'",
        "mcp<2",
        "mcp 2 renamed mcp.server.fastmcp.",
    ),
    Drift(
        r"Descriptors cannot (?:not )?be created directly",
        "protobuf<3.21",
        "Newer versions of protobuf do not accept the generated files of older ones.",
    ),
    Drift(
        r"cannot import name '(?:cached_download|url_to_filename)' from 'huggingface_hub'",
        "huggingface-hub<0.26",
        "huggingface_hub 0.26 removed cached_download.",
    ),
    # Websites and services
    Drift(
        r"cannot import name '(?:url_quote|url_decode|url_encode|parse_rule)' from 'werkzeug",
        "werkzeug<3",
        "Werkzeug 3 removed functions that the project's Flask still uses.",
    ),
    Drift(
        r"cannot import name '(?:escape|Markup|contextfilter|evalcontextfilter)' from 'jinja2'",
        "jinja2<3.1",
        "Jinja2 3.1 removed functions that the project still uses.",
    ),
    Drift(
        r"cannot import name 'soft_unicode' from 'markupsafe'",
        "markupsafe<2.1",
        "MarkupSafe 2.1 removed a function that Jinja2 still uses.",
    ),
    Drift(
        r"cannot import name '(?:JSONEncoder|_app_ctx_stack|_request_ctx_stack|Markup|escape)' "
        r"from 'flask|'Flask' object has no attribute 'before_first_request'",
        "flask<2.3",
        "Flask 2.3 removed names that the project still uses.",
    ),
    Drift(
        r"flask_sqlalchemy[\\/][\s\S]{0,2500}Working outside of application context",
        "flask-sqlalchemy<3",
        "Flask-SQLAlchemy 3 needs an application context where version 2 did not.",
    ),
    Drift(
        r"cannot import name '(?:TimedJSONWebSignatureSerializer|JSONWebSignatureSerializer|json)' "
        r"from 'itsdangerous'",
        "itsdangerous<2.1",
        "ItsDangerous 2.1 removed names that the project still uses.",
    ),
    Drift(
        r"'Engine' object has no attribute 'execute'|Not an executable object: '|"
        r"Textual SQL expression [^\n]* should be explicitly declared as text",
        "sqlalchemy<2",
        "SQLAlchemy 2 no longer runs plain text as SQL.",
    ),
    Drift(
        r"cannot import name '(?:url|patterns)' from 'django\.conf\.urls'|"
        r"cannot import name '(?:ugettext\w*|ungettext\w*)' from 'django\.utils\.translation'|"
        r"cannot import name '(?:force_text|smart_text)' from 'django\.utils\.encoding'",
        "django<4",
        "Django 4 removed functions that the project still uses.",
        11,
    ),
    Drift(
        r"`?BaseSettings`? has been moved to the `?pydantic-settings|"
        r"pydantic\.errors\.PydanticUserError|PydanticImportError",
        "pydantic<2",
        "Pydantic 2 works differently from the version this project was written for.",
    ),
    Drift(
        r"Client\.__init__\(\) got an unexpected keyword argument '(?:proxies|app)'",
        "httpx<0.28",
        "httpx 0.28 removed an option that the project, or a package it uses, still needs.",
    ),
    Drift(
        r"Field\.__init__\(\) got an unexpected keyword argument '(?:missing|default)'",
        "marshmallow<4",
        "marshmallow 4 renamed options that the project still uses.",
    ),
    Drift(
        r"app\.run_server has been replaced by app\.run",
        "dash<3",
        "Dash 3 removed app.run_server.",
    ),
    # Bots
    Drift(
        r"cannot import name '(?:Filters|ParseMode|ChatAction)' from 'telegram|"
        r"Updater\.__init__\(\) got an unexpected keyword argument '(?:use_context|token)'",
        "python-telegram-bot<20",
        "python-telegram-bot 20 works differently from the version this project was written for.",
        11,
    ),
    Drift(
        r"No module named 'aiogram\.(?:contrib|dispatcher\.filters)|"
        r"cannot import name '(?:executor|FSMContext)' from 'aiogram",
        "aiogram<3",
        "aiogram 3 works differently from the version this project was written for.",
        11,
    ),
    Drift(
        r"(?:Client|Bot|BotBase|AutoShardedClient)\.__init__\(\) missing 1 required keyword-only "
        r"argument: 'intents'",
        "discord.py<2",
        "discord.py 2 wants to be told which intents a bot has.",
    ),
    Drift(
        r"module 'tweepy' has no attribute '(?:StreamListener|TweepError)'",
        "tweepy<4",
        "Tweepy 4 removed names that the project still uses.",
    ),
    # Tools
    Drift(
        r"'WebDriver' (?:object )?has no attribute 'find_elements?_by_\w+'",
        "selenium<4.3",
        "Selenium 4.3 removed functions such as find_element_by_id.",
    ),
    Drift(
        r"No module named 'pkg_resources'",
        "setuptools<81",
        "Newer versions of setuptools no longer contain pkg_resources.",
    ),
    Drift(
        r"make_metavar\(\) (?:missing 1 required positional argument: 'ctx'|takes 1 positional)",
        "click<8.2",
        "Click 8.2 does not work with older versions of Typer.",
    ),
    Drift(
        r"cannot import name '_unicodefun' from 'click'",
        "click<8.1",
        "Click 8.1 removed a function that older versions of Black still use.",
    ),
)
# The module of a package, when its name says something else.
_MODULES: Final[dict[str, str]] = {
    "discord.py": "discord",
    "flask-sqlalchemy": "flask_sqlalchemy",
    "pillow": "PIL",
    "protobuf": "google.protobuf",
    "python-telegram-bot": "telegram",
    "scikit-learn": "sklearn",
    "setuptools": "pkg_resources",
}


def _drift(e: Evidence) -> Cause | None:
    """Changes that broke many projects, with the version that still works."""

    if e.part.language != "python":
        return None
    current = int(re.sub(r"\D*3\.", "", e.part.runtime) or 0)
    for drift in _DRIFT:
        match = re.search(drift.pattern, e.output)
        wanted = drift.wanted
        name = re.split(r"[<>=]", wanted, maxsplit=1)[0]
        if match is None or ("dependency-changed", wanted) in e.known or not _uses(e, name):
            continue
        where, story = e.at(match.start()), drift.story
        if drift.python and current > drift.python:
            usable = drift.python in versions.PYTHON_MINORS
            return Cause(
                "runtime-version",
                f"The project needs {wanted}, which is not made for Python 3.{current}.",
                details=(story, _told(e, name)),
                fix=(f"echo 3.{drift.python} > .python-version",)
                if usable
                else (f"Change the code, or say in the README: Python 3.{drift.python}, {wanted}",),
                where=where,
                subject=wanted,
                repairs=(Repair("version", ("python", f"3.{drift.python}")),)
                if usable and not e.local
                else (),
            )
        return Cause(
            "dependency-changed",
            story,
            details=(_told(e, name),),
            fix=(python_fix(e, f'"{wanted}"', test=False),),
            edits=python_edits(e, wanted, test=False),
            where=where,
            subject=wanted,
            repairs=python_repair(e, f"'{wanted}'"),
        )
    return None


def _uses(e: Evidence, package: str) -> bool:
    """Whether a package has anything to do with this failure: other ones may say the same."""

    module = _MODULES.get(package, package)
    return (
        re.search(rf"\b{re.escape(module)}\b", e.output) is not None
        or root_of(module) in e.imports.outside
        or normalized(package) in Project(e.facts.here).declared()
    )


def _told(e: Evidence, package: str) -> str:
    """What the project says about the version of a package."""

    here = e.facts.here
    place = Project(here).declared().get(normalized(package))
    if not place:
        return f"Nothing in the project says which version of {package} it needs."
    file = place if here.first(place) else "pyproject.toml"
    name = re.sub(r"[-_.]+", r"[-_.]+", re.escape(package).replace(r"\-", "-"))
    asked = re.search(
        rf"(?<![\w.-]){name}(?:\[[^\]\n]*\])?\s*((?:===?|[<>~!]=?)[^\s\"';#]+)",
        here.text(file) or "",
        re.IGNORECASE,
    )
    if asked:
        return f"{place} asks for {package}{asked[1].rstrip(',')}."
    return f"{place} does not say which version of {package} it needs."


# A module that is there, and something in it that is not.  Until Python 3.12 a file that hides
# a package is "partially initialized"; newer versions say "consider renaming".
_LACKS: Final = re.compile(
    r"^(?:E +)?(?:ImportError: cannot import name '(?P<name>\w+)' from "
    r"(?P<early>partially initialized module )?'(?P<module>[\w.]+)'"
    r"(?: \(most likely due to a circular import\))?"
    r"(?: \((?P<rename>consider renaming ')?(?P<file>[^()'\n]+))?"
    r"|AttributeError: (?P<early2>partially initialized )?module '(?P<owner>[\w.]+)' "
    r"(?:from '[^'\n]+' )?has no attribute '(?P<attribute>\w+)'"
    r"(?:[^\n]*\(consider renaming '(?P<file2>[^'\n]+)')?"
    r"|ModuleNotFoundError: No module named '(?P<inner>\w+(?:\.\w+)+)')",
    re.MULTILINE,
)
_FRAME: Final = re.compile(
    r"^(?:E +)? *(?:File \"(?P<a>[^\"\n]+)\", line \d+|(?P<b>[^\s:]+\.pyx?):\d+: )", re.MULTILINE
)


def _lacks(e: Evidence) -> Cause | None:
    """A package without a name that the project, or another package, takes from it."""

    if e.part.language != "python" or e.partly:
        return None
    for match in _LACKS.finditer(e.output):
        whole = match["inner"] or f"{match['module'] or match['owner']}.{_name(match)}"
        module, _, name = whole.rpartition(".")
        top = module.split(".", 1)[0]
        cause = _hidden(e, match, top)
        if cause is not None:
            return cause
        if top in STANDARD or top in HOSTS or _is_own(e, _file(match), top):
            continue
        package = package_for(top)
        if {package, normalized(package)} & e.added:
            # Only its name led here, so it may be another package than the project means.
            continue
        where = e.at(match.start())
        frames = list(_FRAME.finditer(e.output, 0, match.start()))
        last = (frames[-1]["a"] or frames[-1]["b"]) if frames else ""
        library = re.search(r"(?:site|dist)-packages/([\w-]+)", last.replace("\\", "/"))
        user = library[1] if library and library[1] != top else where or "The project"
        cause = Cause(
            "dependency-changed",
            f"{user} uses {name} from {module}, which the installed {package} does not have.",
            details=(_told(e, package),),
            fix=(
                f"See which version works for you with: pip show {package}",
                python_fix(e, f"{package}==(that version)", test=False),
            ),
            where=where,
            subject=whole,
        )
        if cause.key not in e.known:
            return cause
    return None


def _name(match: re.Match[str]) -> str:
    return match["name"] or match["attribute"] or ""


def _file(match: re.Match[str]) -> str:
    return (match["file"] or match["file2"] or "").strip()


def _is_own(e: Evidence, file: str, top: str) -> bool:
    """Whether a module is a file of the project, and not an installed package."""

    if file:
        path = relative(file, e.project)
        return "site-packages/" not in path and path in e.facts.tree.entries
    here = e.facts.here
    return any(here.has(f"{root}{top}{end}") for root in ("", "src/") for end in ("", ".py"))


def _hidden(e: Evidence, match: re.Match[str], top: str) -> Cause | None:
    """A file of the project with the name of a package: Python finds the file."""

    here = e.facts.here
    file = relative(_file(match), e.project)
    found = file if file in e.facts.tree.entries else here.full(f"{top}.py")
    if found not in e.facts.tree.entries or posixpath.basename(found) != f"{top}.py":
        return None
    declared = Project(here).declared()
    if top in STANDARD:
        what = f"Python's own module {top}"
    elif normalized(package_for(top)) in declared or top in PACKAGE_NAMES:
        what = f"the package {package_for(top)}"
    else:
        return None
    renamed = posixpath.join(posixpath.dirname(found), f"my_{top}.py")
    return Cause(
        "name-clash",
        f"{found} has the same name as {what}, so Python loads the file instead.",
        fix=(f"git mv {found} {renamed}",),
        where=e.at(match.start()),
        subject=found,
    )


def own_name(e: Evidence) -> Cause | None:
    """A file of the project without a name that another one takes from it."""

    if e.part.language != "python" or e.partly:
        return None
    for match in _LACKS.finditer(e.output):
        file = relative(_file(match), e.project)
        if not match["name"] or file not in e.facts.tree.entries:
            continue
        where, name = e.at(match.start()), match["name"]
        user = where or "The project"
        if match["early"] or match["rename"]:
            return Cause(
                "compile-error",
                f"{user} takes {name} from {file}, and the two files import each other.",
                details=("Python has not finished loading the one when the other needs it.",),
                fix=("Move what both need into a third file.",),
                where=where,
                subject=f"{file}:{name}",
            )
        return Cause(
            "compile-error",
            f"{user} takes {name} from {file}, which has nothing of that name.",
            where=where,
            subject=f"{file}:{name}",
        )
    return None


# "undefined" where the project's code takes something from a package.
_UNDEFINED: Final = re.compile(
    r"Cannot read propert(?:y|ies) of undefined \(reading \\?['\"](?P<name>\w+)\\?['\"]\)"
    r"(?:(?!Cannot read)[\s\S]){0,300}?[( ](?:file://)?(?P<file>[^\s():]+\.[cm]?[jt]sx?):(?P<line>\d+)"
)
_NO_DEFAULT: Final = re.compile(
    r"The requested module '(?P<package>(?:@[\w.-]+/)?[\w.-]+)' does not provide an export named "
    r"'?default'?"
)


def _no_default(e: Evidence) -> Cause | None:
    """A JavaScript package that no longer has a default export."""

    if e.part.language != "node":
        return None
    package = where = ""
    if match := _NO_DEFAULT.search(e.output):
        package, where = match["package"], e.at(match.start())
    for match in _UNDEFINED.finditer(e.output) if not package else ():
        path = e.facts.here.full(relative(match["file"], e.project))
        text = e.facts.tree.text(path) if path in e.facts.tree.entries else None
        if text is None:
            continue
        near = "\n".join(text.splitlines()[max(0, int(match["line"]) - 2) : int(match["line"]) + 2])
        used = re.search(rf"\b(\w+)\s*\.\s*{match['name']}\b", near)
        source = used and re.search(
            rf"^import {used[1]}(?:,[^\n]*)? from ['\"]((?:@[\w.-]+/)?[\w.-]+)['\"]",
            text,
            re.MULTILINE,
        )
        if source:
            package, where = source[1], f"{path}:{match['line']}"
            break
    if not package or package not in dependencies(e.facts.here.json("package.json")):
        return None
    return Cause(
        "dependency-changed",
        f"{where or 'The project'} uses the default export of {package}, which the installed "
        "version does not have.",
        details=(f"Newer versions of {package} export only names.",),
        fix=(
            f"Write: import * as {re.sub(r'.*/|[^0-9A-Za-z_]', '', package)} from '{package}'",
            f"Or ask for an older version of {package} in package.json.",
        ),
        where=where,
        subject=package,
    )


def _security_warning(e: Evidence) -> Cause | None:
    """NuGet learns about a security problem, and from that day nobody can build."""

    match = re.search(
        r"error (NU190[1-4]): Warning As Error: Package '([\w.-]+)' ([\w.-]+) has a known", e.output
    )
    if match is None:
        return None
    return Cause(
        "dependency-changed",
        f"NuGet now warns about a security problem in {match[2]} {match[3]}, and the project "
        "treats warnings as errors.",
        fix=(f"Update {match[2]}, or let the project build with the warning {match[1]}.",),
        subject=match[2],
        repairs=(Repair("variable", ("NuGetAudit=false",)),),
    )


RULES: Final = (_drift, _lacks, _no_default, _security_warning)

__all__ = ["RULES", "own_name"]
