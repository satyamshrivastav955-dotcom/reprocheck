"""The help screen, apart from everything else so that it appears at once."""

from __future__ import annotations

from typing import Final

HELP: Final[str] = """\
Does this project work on somebody else's computer?

  worksthere                        check the project in this folder
  worksthere github.com/user/repo   check somebody else's project
  worksthere homework.zip           check a zip file, or several

It takes only the files that other people get. Then it installs, builds and
tests them in a clean container, and says what is missing.

Commands
  log                 show everything the last check printed
  fix                 make the changes that the last check suggested
  ci                  run the check on GitHub for every push
  doctor              show what is installed on this computer
  clean               delete what this tool stored

Options
  --run COMMAND       run this instead of the project's own tests
  --dry-run           show what would run, and run nothing
  --local             run on this computer instead of in a container
  --twice             build twice and compare the results
  --env NAME=VALUE    set a variable that the project needs
  --timeout SECONDS   stop a step after this time (1200)
  --yes               do not ask before running somebody else's code
  --json              print the result as JSON
  --verbose           show everything the commands print
  --plain             no colors and no moving parts
  --no-cache          download everything again

Exit codes: 0 works, 1 broken, 2 wrong use, 3 could not tell
"""

__all__ = ["HELP"]
