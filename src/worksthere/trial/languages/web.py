"""PHP, Ruby and plain web pages."""

from __future__ import annotations

import re
from collections.abc import Iterable
from typing import Final

from ... import versions
from ..plan import Part, Step
from ..tree import Folder
from .base import HOME, Language, forced

# --- PHP -------------------------------------------------------------------------------

# Extensions that the official image already contains.
_BUILT_IN: Final[frozenset[str]] = frozenset(
    """core ctype curl date dom fileinfo filter hash iconv json libxml mbstring mysqlnd openssl
    pcre pdo pdo_sqlite phar posix random readline reflection session simplexml sodium spl
    sqlite3 standard tokenizer xml xmlreader xmlwriter zlib""".split()
)
_INSTALLER: Final = (
    "curl -fsSL -o /usr/local/bin/install-php-extensions https://github.com/mlocati/"
    "docker-php-extension-installer/releases/latest/download/install-php-extensions "
    "&& chmod +x /usr/local/bin/install-php-extensions && install-php-extensions"
)


def php(folder: Folder, hint: str = "") -> Part | None:
    composer = folder.json("composer.json")
    request = versions.php_version(folder)
    match = re.match(r"\d+\.\d+", hint)
    version = request.version if request else versions.DEFAULT_PHP
    pinned = request is not None and request.source != "composer.json"
    if match and match[0] in versions.PHP_VERSIONS and not pinned:
        version = match[0]
    version = forced(hint) or version
    names = _required(folder)
    part = Part(
        folder=folder.path,
        language="php",
        runtime=f"PHP {version}",
        manager="Composer" if composer else "",
        image=f"php:{version}-cli",
        env={"COMPOSER_NO_INTERACTION": "1", "COMPOSER_PROCESS_TIMEOUT": "0"},
        path=[f"{HOME}/.composer/vendor/bin"],
        notes=[request.note] if request is not None and request.note else [],
        programs=("php", "composer") if composer else ("php",),
    )
    if not composer:
        files = folder.match("*.php")
        if not files:
            return None
        part.steps.append(
            Step(
                "check",
                "find . -name '*.php' -print0 | xargs -0 -n1 php -l > /tmp/php-check "
                "|| { grep -v '^No syntax errors' /tmp/php-check; exit 1; }",
                files[0],
                shown=f"php -l, {len(files)} file{'s' if len(files) != 1 else ''}",
            )
        )
        return part
    part.packages += ["git", "unzip"]
    part.prepare.append(php_tools(folder))
    locked = folder.first("composer.lock")
    part.steps.append(
        Step(
            "install",
            "composer install --no-progress",
            locked or "composer.json",
            fallback="composer update --no-progress" if locked else "",
            warning="composer.lock is out of date. Run: composer update" if locked else "",
        )
    )
    if folder.first("artisan") and folder.first(".env.example"):
        part.steps.append(
            Step(
                "setup",
                "cp .env.example .env && php artisan key:generate",
                ".env.example",
                windows="copy .env.example .env && php artisan key:generate",
            )
        )
    scripts = composer.get("scripts")
    scripts = scripts if isinstance(scripts, dict) else {}
    test = next(
        (name for name in ("test", "tests", "phpunit", "test:unit") if name in scripts), None
    )
    if test:
        part.steps.append(
            Step("test", f"composer {'run ' if ':' in test else ''}{test}", "composer.json")
        )
    elif folder.first("artisan"):
        part.steps.append(Step("test", "php artisan test", "artisan"))
    elif "pestphp/pest" in names:
        part.steps.append(Step("test", "vendor/bin/pest", "composer.json"))
    elif folder.first("phpunit.xml", "phpunit.xml.dist", "phpunit.dist.xml"):
        program = "simple-phpunit" if "symfony/phpunit-bridge" in names else "phpunit"
        program = "phpunit" if "phpunit/phpunit" in names else program
        part.steps.append(Step("test", f"vendor/bin/{program}", "phpunit.xml"))
    return part


def php_tools(folder: Folder, also: Iterable[str] = ()) -> str:
    """Composer, and the extensions that the official image does not have."""

    names = {name.removeprefix("ext-").lower() for name in _required(folder, "ext-")}
    # The packages of the project need extensions too.
    lock = folder.json("composer.lock")
    for table in (lock.get("packages"), lock.get("packages-dev")):
        for package in table if isinstance(table, list) else ():
            wanted = package.get("require") if isinstance(package, dict) else None
            for name in wanted if isinstance(wanted, dict) else ():
                if re.fullmatch(r"ext-[\w-]+", name):
                    names.add(name.removeprefix("ext-").lower())
    names |= {name.lower() for name in also}
    names -= {"none", "opcache", "mysql", "sqlite", "ereg", "mssql", "sybase_ct"}
    return f"{_INSTALLER} @composer {' '.join(sorted(names - _BUILT_IN))}".rstrip()


def _required(folder: Folder, prefix: str = "") -> list[str]:
    composer = folder.json("composer.json")
    tables = (composer.get("require"), composer.get("require-dev"))
    return [
        name
        for table in tables
        if isinstance(table, dict)
        for name in table
        if name.startswith(prefix)
    ]


PHP: Final = Language("php", "PHP", ("composer.json", "artisan"), (".php",), php, loose=True)


# --- Ruby ------------------------------------------------------------------------------


def ruby(folder: Folder, hint: str = "") -> Part | None:
    request = versions.ruby_version(folder)
    match = re.search(r"\d+\.\d+", hint)
    version = request.version if request else versions.DEFAULT_RUBY
    if match and match[0] in versions.RUBY_VERSIONS and request is None:
        version = match[0]
    version = forced(hint) or version
    gemfile = folder.text("Gemfile") or ""
    part = Part(
        folder=folder.path,
        language="ruby",
        runtime=f"Ruby {version}",
        manager="Bundler" if gemfile else "",
        image=f"ruby:{version}-bookworm",
        env={"BUNDLE_SILENCE_ROOT_WARNING": "1", "BUNDLE_JOBS": "4", "LANG": "C.UTF-8"},
        notes=[request.note] if request is not None and request.note else [],
        programs=("ruby", "bundle") if gemfile else ("ruby",),
    )
    if not gemfile:
        scripts = folder.top("*.rb")
        if not scripts:
            return None
        part.steps.append(Step("check", f"ruby -c {' '.join(scripts[:50])}", scripts[0]))
        return part
    lock = folder.text("Gemfile.lock") or ""
    bundler = re.search(r"BUNDLED WITH\s+(\d+[\d.]*)", lock)
    if bundler:
        part.tools.append(f"gem install --silent bundler -v {bundler[1]}")
    if lock and not re.search(r"^\s+(?:ruby|x86_64-linux(?:-gnu)?)\s*$", lock, re.MULTILINE):
        # The lockfile was written on another system, which Bundler refuses when frozen.
        part.warnings.append(
            "Gemfile.lock has no Linux entry. Run: bundle lock --add-platform x86_64-linux"
        )
    part.steps.append(Step("install", "bundle install", "Gemfile"))
    rails = bool(folder.first("bin/rails", "config/application.rb"))
    if rails:
        part.env["RAILS_ENV"] = "test"
    if folder.has("spec") and re.search(r"rspec", gemfile + lock + _gemspecs(folder)):
        part.steps.append(Step("test", "bundle exec rspec", "spec"))
    elif rails and folder.has("test"):
        part.steps.append(Step("test", "bin/rails test", "test", windows="ruby bin/rails test"))
    elif folder.first("Rakefile"):
        tasks = folder.text("Rakefile") or ""
        named = re.search(r"TestTask|task\s*[(:]?\s*[\"':]?test|Minitest", tasks)
        if named or folder.has("spec") or folder.has("test"):
            task = "test" if named else ""
            part.steps.append(Step("test", f"bundle exec rake {task}".rstrip(), "Rakefile"))
    return part


def _gemspecs(folder: Folder) -> str:
    return "\n".join(folder.text(name) or "" for name in folder.top("*.gemspec"))


RUBY: Final = Language(
    "ruby", "Ruby", ("Gemfile", "Rakefile", "*.gemspec"), (".rb", ".erb", ".rake"), ruby, loose=True
)


# --- plain web pages -------------------------------------------------------------------


def pages(folder: Folder, hint: str = "") -> Part | None:
    """HTML files: nothing to install, but every file they use has to be there."""

    count = len(folder.match("*.html", "*.htm"))
    if not count:
        return None
    return Part(
        folder=folder.path,
        language="pages",
        runtime="Web pages",
        manager="",
        image="",
        steps=[
            Step("files", "", "HTML and CSS files", shown=f"{count} page{'s' if count > 1 else ''}")
        ],
    )


PAGES: Final = Language("pages", "Web pages", (), (".html", ".htm"), pages, loose=True)

__all__ = ["PAGES", "PHP", "RUBY", "php_tools"]
