"""JavaScript and TypeScript: npm, Yarn, pnpm, Bun, Deno and plain Node programs."""

from __future__ import annotations

import re
import shlex
from typing import Any, Final

from ... import versions
from ..plan import Part, Step, variables
from ..tree import Folder
from .base import HOME, Language, forced, plural, readme_version, start

# "npm init" writes this script; it means that there are no tests.
_NO_TESTS: Final = re.compile(r"no test specified|^\s*(?:echo\b[^&|;]*|exit \d|true|:)\s*$")
_BROWSER: Final = re.compile(
    r"\b(?:cypress|playwright|karma|testcafe|nightwatch|wdio|puppeteer|ng (?:test|e2e)|"
    r"web-test-runner|wtr|storybook|electron|vscode-test)\b"
)
# These need no script and answer "does it compile?".
_WATCHING: Final = re.compile(r"\b(?:nodemon|--watch(?!All=false)|-w)\b")


def _scripts(package: dict[str, Any]) -> dict[str, str]:
    table = package.get("scripts")
    if not isinstance(table, dict):
        return {}
    return {name: text for name, text in table.items() if isinstance(text, str)}


# Programs whose package has another name.
_PROGRAM_PACKAGES: Final[dict[str, str]] = {
    "astro": "astro",
    "babel": "@babel/cli",
    "babel-node": "@babel/node",
    "cap": "@capacitor/cli",
    "craco": "@craco/craco",
    "dotenv": "dotenv-cli",
    "eleventy": "@11ty/eleventy",
    "firebase": "firebase-tools",
    "graphql-codegen": "@graphql-codegen/cli",
    "grunt": "grunt-cli",
    "gulp": "gulp-cli",
    "nest": "@nestjs/cli",
    "netlify": "netlify-cli",
    "ng": "@angular/cli",
    "playwright": "@playwright/test",
    "react-router": "@react-router/dev",
    "remix": "@remix-run/dev",
    "run-p": "npm-run-all",
    "run-s": "npm-run-all",
    "sequelize": "sequelize-cli",
    "svelte-kit": "@sveltejs/kit",
    "swc": "@swc/cli",
    "tailwindcss": "@tailwindcss/cli",
    "tsc": "typescript",
    "vue-cli-service": "@vue/cli-service",
    "webpack": "webpack-cli",
    "webpack-dev-server": "webpack-dev-server",
}
_PROGRAMS: Final[frozenset[str]] = frozenset(
    """ava c8 concurrently copyfiles cross-env cypress drizzle-kit electron electron-builder env-cmd
    esbuild eslint expo gatsby http-server husky jasmine jest json-server karma knex lerna
    live-server mocha next nodemon npm-run-all nuxt nx nyc parcel pm2 prettier prisma react-scripts
    rimraf rollup sass serve serverless shx storybook stylelint tap ts-node ts-node-dev tsup tsx
    turbo typeorm typedoc vite vitest wait-on wrangler zx""".split()
)


def package_of_script(name: str) -> str | None:
    """The package on npm that brings a program, when it is a known one."""

    return _PROGRAM_PACKAGES.get(name) or (name if name in _PROGRAMS else None)


def dependencies(package: dict[str, Any]) -> dict[str, str]:
    """Every package the project declares, with the wanted range."""

    found: dict[str, str] = {}
    for key in (
        "dependencies",
        "devDependencies",
        "peerDependencies",
        "optionalDependencies",
    ):
        table = package.get(key)
        if isinstance(table, dict):
            found.update({name: text for name, text in table.items() if isinstance(text, str)})
    return found


def manager_of(folder: Folder) -> tuple[str, str]:
    """The package manager and, when the project names one, its version."""

    declared = folder.json("package.json").get("packageManager")
    match = re.match(r"(npm|yarn|pnpm|bun)@(\d[\w.-]*)", declared or "") if declared else None
    named = (match[1], match[2]) if match else ("", "")
    locks = (
        ("pnpm", "pnpm-lock.yaml"),
        ("yarn", "yarn.lock"),
        ("bun", "bun.lock"),
        ("bun", "bun.lockb"),
        ("npm", "package-lock.json"),
        ("npm", "npm-shrinkwrap.json"),
    )
    present = [name for name, file in locks if folder.first(file)]
    if named[0] and (not present or named[0] in present):
        return named
    if present:
        return present[0], ""
    if folder.first("pnpm-workspace.yaml"):
        return "pnpm", ""
    # "bun init" adds the types, but the lockfile only comes with the first package.
    bun = {"@types/bun", "bun-types"} & set(dependencies(folder.json("package.json")))
    if bun or folder.first("bunfig.toml"):
        return "bun", ""
    return _told_manager(folder), ""


def _told_manager(folder: Folder) -> str:
    """Without a lockfile, only the README says which package manager people use."""

    text = folder.text(folder.first("README.md", "readme.md", "Readme.md", "README") or "") or ""
    if re.search(r"\bnpm (?:install|i|ci|start|run|test)\b", text):
        return "npm"
    commands = r"(?: install| add| start| dev| build| test| run)?(?=[\s`$]|$)"
    found = re.search(rf"(?:^|[`$] ?|\brun )(yarn|pnpm){commands}", text, re.MULTILINE)
    return found[1] if found else "npm"


def _pnpm_for(folder: Folder) -> str:
    """The pnpm release that wrote the lockfile; another one rejects it."""

    text = (folder.text("pnpm-lock.yaml") or "")[:400]
    match = re.search(r"lockfileVersion:\s*'?(\d+)", text)
    return {"5": "7", "6": "8", "9": "10"}.get(match[1], "10") if match else "10"


def _install(folder: Folder, manager: str, version: str) -> tuple[Step, list[str]]:
    """The install step, and what an administrator has to add first."""

    if manager == "pnpm":
        locked = folder.first("pnpm-lock.yaml")
        step = Step(
            "install",
            "pnpm install --frozen-lockfile" if locked else "pnpm install",
            locked or "package.json",
            fallback="pnpm install --no-frozen-lockfile" if locked else "",
            warning="pnpm-lock.yaml is out of date. Run: pnpm install" if locked else "",
        )
        return step, [f"npm install --global --silent pnpm@{version or _pnpm_for(folder)}"]
    if manager == "yarn":
        modern = bool(folder.first(".yarnrc.yml")) or version[:1] in {"2", "3", "4"}
        locked = folder.first("yarn.lock")
        strict = "yarn install --immutable" if modern else "yarn install --frozen-lockfile"
        step = Step(
            "install",
            strict if locked else "yarn install",
            locked or "package.json",
            fallback="yarn install --no-immutable" if modern else "yarn install",
            warning="yarn.lock is out of date. Run: yarn install" if locked else "",
        )
        if modern:
            corepack = "npm install --global --silent --force corepack@latest && corepack enable"
            return step, [corepack]
        # The images of Node 26 and later no longer contain it.
        return step, ["command -v yarn > /dev/null || npm install --global --silent yarn"]
    if manager == "bun":
        locked = folder.first("bun.lock", "bun.lockb")
        step = Step(
            "install",
            "bun install --frozen-lockfile" if locked else "bun install",
            locked or "package.json",
            fallback="bun install" if locked else "",
            warning=f"{locked} is out of date. Run: bun install" if locked else "",
        )
        return step, [f"npm install --global --silent bun@{version or 'latest'}"]
    locked = folder.first("package-lock.json", "npm-shrinkwrap.json")
    step = Step(
        "install",
        "npm ci" if locked else "npm install",
        locked or "package.json",
        fallback="npm install" if locked else "",
        warning=f"{locked} is out of date. Run: npm install" if locked else "",
    )
    return step, [f"npm install --global --silent npm@{version}"] if version else []


def _run(manager: str, script: str) -> str:
    if script in {"test", "start"}:
        return f"{manager} {'run ' if manager == 'bun' else ''}{script}"
    return f"{manager} run {script}"


def _version(folder: Folder, hint: str) -> tuple[str, list[str]]:
    wanted = forced(hint)
    if wanted:
        return wanted, []
    request = versions.node_version(folder)
    if request is not None and request.source != "package.json engines":
        return request.version, [request.note] if request.note else []
    major = versions.node_major(hint) if hint else None
    if major in versions.NODE_MAJORS:
        return str(major), []
    if request is not None:
        return request.version, []
    named = readme_version(folder, r"Node(?:\.?js)?", r"\d\d")
    if named and int(named) in versions.NODE_MAJORS:
        return named, []
    return str(versions.DEFAULT_NODE), []


def recipe(folder: Folder, hint: str = "") -> Part | None:
    if folder.first("deno.json", "deno.jsonc", "deno.lock") and not folder.first("package.json"):
        return _deno(folder)
    package = folder.json("package.json")
    version, notes = _version(folder, hint)
    manager, wanted = manager_of(folder) if package else ("", "")
    part = Part(
        folder=folder.path,
        language="node",
        runtime=f"Node {version}",
        manager=manager,
        image=f"node:{version}-{'bullseye' if version in {'12', '14'} else 'bookworm'}",
        notes=notes,
        env={
            "npm_config_update_notifier": "false",
            "npm_config_fund": "false",
            "npm_config_audit": "false",
            "npm_config_prefix": f"{HOME}/.npm-global",
            "COREPACK_ENABLE_DOWNLOAD_PROMPT": "0",
            "HUSKY": "0",
            "NEXT_TELEMETRY_DISABLED": "1",
            "ASTRO_TELEMETRY_DISABLED": "1",
            "NUXT_TELEMETRY_DISABLED": "1",
            "NG_CLI_ANALYTICS": "false",
            "PUPPETEER_SKIP_DOWNLOAD": "1",
            "CYPRESS_INSTALL_BINARY": "0",
        },
        path=[f"{HOME}/.npm-global/bin"],
        programs=("node", manager) if manager else ("node",),
    )
    if not package:
        _plain(folder, part)
        return part
    step, prepare = _install(folder, manager, wanted)
    locks = ("package-lock.json", "yarn.lock", "pnpm-lock.yaml", "bun.lock", "bun.lockb")
    # An install also links the members of a workspace.
    workspace = "workspaces" in package or folder.first("pnpm-workspace.yaml")
    if dependencies(package) or workspace or folder.first(*locks):
        part.steps.append(step)
    part.prepare += prepare
    scripts = _scripts(package)
    if "build" in scripts and not _WATCHING.search(scripts["build"]):
        if "tauri build" in scripts["build"]:
            _add_tauri(folder, part)
        else:
            part.steps.append(Step("build", _run(manager, "build"), "package.json"))
    _add_tests(folder, part, scripts, manager)
    if not part.named("test", "build"):
        _add_start(folder, part, package, scripts, manager)
    return part


def _add_tauri(folder: Folder, part: Part) -> None:
    """Of a desktop program with Rust inside, only the pages are built here."""

    settings = folder.json("src-tauri/tauri.conf.json").get("build")
    command = settings.get("beforeBuildCommand") if isinstance(settings, dict) else None
    if isinstance(command, str) and command:
        part.steps.append(Step("build", command, "src-tauri/tauri.conf.json"))
    part.notes.append("The window around the pages is built with Rust. That was not checked.")


def _add_tests(folder: Folder, part: Part, scripts: dict[str, str], manager: str) -> None:
    ci = variables({"CI": "true"})
    names = [name for name in ("test", "test:unit", "test:ci", "unit") if name in scripts]
    usable = [name for name in names if not _NO_TESTS.search(scripts[name])]
    plain = [name for name in usable if not _BROWSER.search(scripts[name])]
    if plain:
        name = plain[0]
        command = _run(manager, name)
        if _WATCHING.search(scripts[name]) and "jest" in scripts[name]:
            command += " -- --watchAll=false" if manager == "npm" else " --watchAll=false"
        part.steps.append(Step("test", command, "package.json", env=ci))
    elif usable:
        part.notes.append("The tests need a browser, so they were not run.")
    elif not names:
        # Both Node and Bun find their own tests without a script.
        files = folder.match("*.test.[jt]s", "*.test.[jt]sx", "*.test.mjs", "test/*.[jt]s")
        text = " ".join(folder.text(name) or "" for name in files[:200])
        if re.search(r"['\"]bun:test['\"]", text) and manager == "bun":
            part.steps.append(Step("test", "bun test", "test files", env=ci))
        elif re.search(r"['\"]node:test['\"]", text) and not scripts:
            part.steps.append(Step("test", "node --test", "test files", env=ci))


def _add_start(
    folder: Folder, part: Part, package: dict[str, Any], scripts: dict[str, str], manager: str
) -> None:
    typed = folder.first("tsconfig.json") and "typescript" in dependencies(package)
    if typed:
        # Programs such as tsx start in spite of a wrong type.
        part.steps.append(Step("build", "npx tsc --noEmit", "tsconfig.json", advisory=True))
    name = next((name for name in ("start", "dev", "serve") if name in scripts), None)
    if name is not None and not re.search(r"\belectron\b|\bexpo\b|react-native", scripts[name]):
        part.steps.append(start(_run(manager, name), "package.json"))
        return
    main = package.get("main") or package.get("module")
    entry = main if isinstance(main, str) and folder.first(main) else None
    entry = entry or folder.first("index.js", "server.js", "app.js", "main.js", "src/index.js")
    if manager == "bun":
        # Bun runs TypeScript as it is.
        entry = entry or folder.first("index.ts", "src/index.ts", "index.tsx")
    runner = "bun run" if manager == "bun" else "node"
    if entry and (manager == "bun" or not typed):
        part.steps.append(start(f"{runner} {entry}", "package.json"))
        return
    own = package.get("bin")
    program = next(iter(own.values()), None) if isinstance(own, dict) else own
    if isinstance(program, str) and folder.first(program):
        part.steps.append(start(f"{runner} {program} --help", "package.json", advisory=True))


def _plain(folder: Folder, part: Part) -> None:
    """JavaScript files without a ``package.json``."""

    scripts = folder.top("*.js", "*.mjs", "*.cjs")
    entry = folder.first("index.js", "main.js", "app.js", "server.js") or (
        scripts[0] if len(scripts) == 1 else None
    )
    if entry and not _for_browsers(folder, entry) and not _JSX.search(folder.text(entry) or ""):
        part.steps.append(start(f"node {entry}", entry))
        return
    if not scripts:
        scripts = [path for path in folder.match("*.js", "*.mjs") if not _FOREIGN.search(path)]
    kept = scripts[:20]
    # Node cannot read the tags of React, and the other files alone prove nothing.
    if kept and not any(_JSX.search(folder.text(path) or "") for path in scripts):
        part.steps.append(
            Step(
                "check",
                " && ".join(f"node --check {shlex.quote(path)}" for path in kept),
                kept[0],
                shown=f"node --check, {plural(len(kept), 'file')}",
            )
        )


_JSX: Final = re.compile(
    r"(?:^|[(,?:=>&]|\breturn)\s*<(?:[A-Za-z][\w.]*(?:\s+[\w-]+=|\s*/?>)|>)", re.M
)


_FOREIGN: Final = re.compile(r"(?:^|/)(?:node_modules|vendor|third_party|dist|build)/|\.min\.js$")
_PAGE_ONLY: Final = re.compile(
    r"\b(?:document|window|chrome|browser)\.\w|\b(?:localStorage|jQuery|customElements|GM_\w+)\b|"
    r"^// ==UserScript==|\$\(",
    re.MULTILINE,
)
_NODE_ONLY: Final = re.compile(
    r"\brequire\(|\bprocess\.(?:argv|env|exit|stdin|stdout)\b|['\"]node:\w|\bmodule\.exports\b|"
    r"\bfrom ['\"](?:fs|path|http|https|os|child_process|readline|url|express)['\"]"
)


def _for_browsers(folder: Folder, path: str) -> bool:
    """Whether a script belongs to a web page or to an extension of a browser."""

    text = folder.text(path) or ""
    return bool(_PAGE_ONLY.search(text)) and not _NODE_ONLY.search(text)


def _deno(folder: Folder) -> Part:
    config = folder.json("deno.json")
    tasks = config.get("tasks")
    part = Part(
        folder=folder.path,
        language="node",
        runtime="Deno 2",
        manager="",
        image="denoland/deno:debian",
        env={"DENO_DIR": f"{HOME}/.cache/deno", "DENO_NO_UPDATE_CHECK": "1"},
        programs=("deno",),
    )
    if isinstance(tasks, dict) and "test" in tasks:
        part.steps.append(Step("test", "deno task test", "deno.json"))
    elif folder.match("*_test.ts", "*.test.ts", "*_test.js"):
        part.steps.append(Step("test", "deno test --allow-all", "test files"))
    else:
        entry = folder.first("main.ts", "mod.ts", "index.ts", "server.ts", "main.js")
        if entry:
            part.steps.append(Step("build", f"deno check {entry}", entry))
    return part


LANGUAGE: Final = Language(
    name="node",
    title="JavaScript",
    manifests=("package.json", "deno.json", "deno.jsonc"),
    suffixes=(".js", ".ts", ".jsx", ".tsx", ".mjs", ".cjs", ".vue", ".svelte", ".mts"),
    recipe=recipe,
    loose=True,
)

__all__ = ["LANGUAGE", "dependencies", "manager_of", "package_of_script", "recipe"]
