"""Write the files for Homebrew and Scoop from the finished programs of a release.

    python packaging/manifests.py 1.0.0 FOLDER

FOLDER holds the programs.  The checksums, the formula and the manifest are written there.
"""

from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

REPOSITORY = "https://github.com/satyamshrivastav955-dotcom/worksthere"
ABOUT = "Check whether a project works on somebody else's computer"
PROGRAMS = {
    "macos-arm64": "worksthere-macos-arm64",
    "macos-x64": "worksthere-macos-x64",
    "linux-arm64": "worksthere-linux-arm64",
    "linux-x64": "worksthere-linux-x64",
    "windows-x64": "worksthere-windows-x64.exe",
}


def checksums(folder: Path) -> dict[str, str]:
    """The SHA-256 of every program; a missing one stops the release."""

    return {
        name: hashlib.sha256((folder / name).read_bytes()).hexdigest() for name in PROGRAMS.values()
    }


def formula(version: str, sums: dict[str, str]) -> str:
    def place(system: str, chip: str) -> str:
        name = PROGRAMS[f"{system}-{chip}"]
        return (
            f"    on_{'arm' if chip == 'arm64' else 'intel'} do\n"
            f'      url "{REPOSITORY}/releases/download/v{version}/{name}"\n'
            f'      sha256 "{sums[name]}"\n'
            "    end\n"
        )

    return (
        "class Worksthere < Formula\n"
        f'  desc "{ABOUT}"\n'
        f'  homepage "{REPOSITORY}"\n'
        f'  version "{version}"\n'
        '  license "MIT"\n\n'
        f"  on_macos do\n{place('macos', 'arm64')}{place('macos', 'x64')}  end\n\n"
        f"  on_linux do\n{place('linux', 'arm64')}{place('linux', 'x64')}  end\n\n"
        "  def install\n"
        '    bin.install Dir["worksthere-*"].first => "worksthere"\n'
        "  end\n\n"
        "  test do\n"
        '    assert_match version.to_s, shell_output("#{bin}/worksthere --version")\n'
        "  end\n"
        "end\n"
    )


def scoop(version: str, sums: dict[str, str]) -> str:
    name = PROGRAMS["windows-x64"]
    address = f"{REPOSITORY}/releases/download/v%s/{name}#/worksthere.exe"
    return (
        json.dumps(
            {
                "version": version,
                "description": ABOUT + ".",
                "homepage": REPOSITORY,
                "license": "MIT",
                "architecture": {
                    "64bit": {"url": address % version, "hash": sums[name]},
                },
                "bin": "worksthere.exe",
                "checkver": "github",
                "autoupdate": {
                    "architecture": {"64bit": {"url": address % "$version"}},
                    "hash": {"url": "$baseurl/SHA256SUMS"},
                },
            },
            indent=4,
        )
        + "\n"
    )


def main(version: str, folder: Path) -> None:
    sums = checksums(folder)
    lines = "".join(f"{value}  {name}\n" for name, value in sorted(sums.items()))
    for name, text in (
        ("SHA256SUMS", lines),
        ("worksthere.rb", formula(version, sums)),
        ("worksthere.json", scoop(version, sums)),
    ):
        (folder / name).write_text(text, encoding="utf-8", newline="\n")


if __name__ == "__main__":
    main(sys.argv[1], Path(sys.argv[2]))
