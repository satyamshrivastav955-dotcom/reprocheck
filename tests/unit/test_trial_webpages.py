"""Web pages and browser extensions: every file that they name has to be there."""

from __future__ import annotations

from worksthere.trial.facts import Facts
from worksthere.trial.tree import needs_history, reads_old_files
from worksthere.trial.webpages import broken_links

from .trial_projects import MemoryTree

PAGE = '<script src="popup.js"></script>'
MANIFEST = """{
  "manifest_version": 3,
  "background": {"service_worker": "worker.js"},
  "action": {"default_popup": "popup.html"},
  "icons": {"16": "icons/16.png"}
}"""


def test_the_files_of_a_browser_extension() -> None:
    files = {"manifest.json": MANIFEST, "popup.html": PAGE, "popup.js": "", "icons/16.png": ""}
    whole = {**files, "worker.js": ""}

    assert broken_links(Facts(MemoryTree(whole))) == []
    (cause,) = broken_links(Facts(MemoryTree(files)))
    assert cause.headline == "manifest.json:3 uses worker.js, which is not in the project."


def test_another_manifest_names_no_files_of_an_extension() -> None:
    files = {"manifest.json": '{"icons": [{"src": "a.png"}]}', "index.html": "<p>Hello</p>"}
    assert broken_links(Facts(MemoryTree(files))) == []


def test_a_version_from_git_tags_needs_the_history() -> None:
    package = '<PackageReference Include="GitVersion.MsBuild" Version="5.12.0" />'
    assert needs_history(MemoryTree({"app.sln": "", "src/app/app.csproj": package}))
    assert not needs_history(MemoryTree({"app.sln": "", "src/app/app.csproj": "<Project />"}))


def test_some_version_tools_need_the_old_files_too() -> None:
    build = '<PackageReference Include="GitVersion.MsBuild" Version="5.12.0" />'

    assert reads_old_files(MemoryTree({"app.csproj": build}))
    assert reads_old_files(MemoryTree({"src/Directory.Build.props": build}))
    assert not reads_old_files(MemoryTree({"pyproject.toml": 'requires = ["setuptools-scm"]'}))
