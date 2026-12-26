# Does it work on real projects?

The sample projects in `tests/containers` were made for this tool, so they show that it does
what it was built for. They do not show how it does on projects that nobody prepared. This
study does.

The rules below were written before the first of these projects was built.

## The two questions

1. **How often does it give an answer?** The goal: at least 80 of 100 projects get WORKS or
   BROKEN, and not COULDN'T TELL.
2. **Is the answer right?** The goal: no WORKS is wrong. Every BROKEN is checked too.

## How the projects were chosen

[choose.py](choose.py) asks GitHub's search for projects of a random time window and picks one
at random. The seed is written in the command, and nobody picks a project by hand.

- One half is **known**: 500 stars or more, with a change in December 2025 or later.
- The other half is **small**: at most 20 stars, made in 2024 or later. Most projects of
  students look like this.
- How many projects come from which language is fixed in the script.
- Left out are only projects that the documentation says cannot be checked: apps for phones,
  game engines, graphics card code and microcontrollers.
  The script counted them while it drew: 5 for the development list (4 Android apps, 1 for
  graphics cards), 19 for the held-out list (18 Android apps, 1 for microcontrollers), 4 for the
  second practice list, 8 for the fresh list and 12 for the final list (8 Android apps, 1 iOS
  app, 2 for graphics cards, 1 for microcontrollers).
- [seen.txt](seen.txt) lists projects whose public workflow files were read while the tool was
  written. They cannot be chosen.
- Every project is pinned to one commit.

A list is never changed after it was drawn. A second list for practice was drawn on 25 December
2026, before the held-out projects ran, because three rounds on the first one had made its results
too good to be a fair guess.

| List | Projects | Command | Purpose |
| --- | ---: | --- | --- |
| [development.tsv](development.tsv) | 60 | `choose.py development --seed 1 --size 30` | Finding mistakes and fixing them. These results do not count. |
| [practice.tsv](practice.tsv) | 60 | `choose.py practice --seed 3 --size 30` | The same, with projects that the tool had never met. First run: 82% got an answer. |
| [held-out.tsv](held-out.tsv) | 100 | `choose.py held-out --seed 2 --size 50` | The first fair result. Its mistakes were then fixed, so later runs do not count. |
| [practice-2.tsv](practice-2.tsv) | 50 | `choose.py practice-2 --seed 5 --size 25` | One more round of finding mistakes. |
| [fresh.tsv](fresh.tsv) | 100 | `choose.py fresh --seed 4 --size 50` | The second fair result. Its mistakes were then fixed too. |
| [final.tsv](final.tsv) | 100 | `choose.py final --seed 6 --size 50` | The last fair result. The tool runs on it once, and whatever comes out is published. |

## How it runs

[run.py](run.py) does what a person would do: `worksthere https://github.com/owner/name`, with
no settings and no help. It runs on the free machines of GitHub Actions (4 processors, 16 GB of
memory), because it runs the code of strangers. A project gets 45 minutes.

## How it is counted

- The **first run** on `held-out.tsv`, `fresh.tsv` and `final.tsv` counts. What gets better afterwards, because a mistake was
  found there, is reported next to it and not instead of it.
- **WORKS is wrong** if a person who follows the README on a fresh computer, with the runtime
  that the result names, would not get this far.
- **BROKEN is wrong** if the named reason is not the reason, or if the project works for
  somebody who follows its README.
- **COULDN'T TELL** is never counted as right, whatever the reason was.
- Every verdict of the 100 projects is checked by hand: the log, the files of that commit and,
  where the project has one, the result of its own CI for the same commit.
- The misses are listed one by one.

## Results

### First run on the final list, 26 December 2026

100 more projects that the tool had never met. **One goal was met and one was not**: no WORKS is
wrong, but only 72 of 100 got an answer.

| | Projects | Right | Wrong |
| --- | ---: | ---: | ---: |
| WORKS | 41 | 41 | 0 |
| BROKEN | 31 | 18 | 13 |
| COULDN'T TELL | 28 | | |

59 of the 72 answers were right. Five projects were rightly called WORKS, but with the words "It has
no tests", although they have tests that were not run: factoriolab/factoriolab, stoplightio/spectral,
VcDevel/Vc, google-research/big_vision and convex/components-submissions-directory.

All verdicts: [results/final-1.tsv](results/final-1.tsv), the hand-check:
[results/final-1-checked.tsv](results/final-1-checked.tsv). The misses:

| Project | Verdict | What was wrong |
| --- | --- | --- |
| tuna/blogroll | BROKEN | The workflow makes the missing file. |
| Henry-23/VideoChat | BROKEN | It cannot be installed, but because CMake 4 refuses an old package and not because of the age of that package. |
| exercism/python | BROKEN | The files are gaps for students to fill in. Its own CI tests the solutions. |
| MurhafSousli/ngx-gallery | BROKEN | The 7 tests control a browser and its clock. They pass in its own CI. |
| dbeaver/dbeaver | BROKEN | Its wiki tells people to clone a second repository beside it. |
| microsoft/ProcMon-Linux | BROKEN | BUILD.md tells people to install SysinternalsEBPF first. That brings the missing header. |
| waf/CSharpRepl | BROKEN | 15 of 598 tests failed here, and all pass in its own CI. |
| yueqirex/fMRLRec | BROKEN | The versions do not fit together, but the advice was wrong: Python 3.11 is too new for its torch. |
| OminousIndustries/FiverrAutomation | BROKEN | The missing module is part of OmniParser, and the README tells people to clone that. |
| yukinashiGG/blender-surface-weight-paint | BROKEN | The file runs inside Blender, which brings numpy along. |
| sdatkinson/NAMTrainerColab | BROKEN | The notebook for Google Colab installs the package itself, in the same cell. |
| StarLight-noob-dev/IST-EPI-WS2526 | BROKEN | A lesson shows this error on purpose, as the comment on that line says. |
| fnusatvik07/agent-builder-thinkinginglanggraph | BROKEN | fastapi is declared, as an extra of the project in that folder, and the README asks for the missing key. |

So a WORKS can be trusted. A BROKEN is a strong hint: read the reason it gives before you believe it.

### Second run on the final list, 26 December 2026

The same 100 projects, after the mistakes above were worked on. The tool had learned from these
projects, so this run **does not count** and changes no number above. It gave 43 WORKS, 26 BROKEN and
31 COULDN'T TELL. Only the verdicts and reasons that changed were read again, not all of them. Seven of
the thirteen misses are gone: four got no answer any more, and three are now WORKS. An eighth now
gives the right reason. exercism/python, waf/CSharpRepl and yueqirex/fMRLRec are still wrong. The two
notebook projects at the end of the table were still wrong in this run, and were worked on after it.

All verdicts: [results/final-2.tsv](results/final-2.tsv).

### First run on the held-out list, 25 December 2026

This is the result that counts. **Neither goal was met.**

| | Projects | Right | Wrong |
| --- | ---: | ---: | ---: |
| WORKS | 46 | 44 | 2 |
| BROKEN | 32 | 18 | 14 |
| COULDN'T TELL | 21 | | |
| Not checked at all (firmware for a microcontroller) | 1 | | |

78 of 100 projects got an answer, and 62 of these 78 answers were right. Two more projects were
rightly called WORKS, but with the words "passes its tests" although they have no tests:
nekorobi-0/CompactMekaniasmMachines and dimtpap/coppwr.

Every verdict is in [results/held-out-1.tsv](results/held-out-1.tsv), and what the hand-check
said about it in [results/held-out-1-checked.tsv](results/held-out-1-checked.tsv). The misses:

| Project | Verdict | What was wrong |
| --- | --- | --- |
| python/packaging.python.org | BROKEN | The project starts its tests with nox, and the check used pytest. |
| mrpowers-io/quinn | BROKEN | The oldest entry of its test matrix was chosen: Spark 2.4 needs Python 3.7. The newer ones work. |
| OWASP/DevSecOpsGuideline | BROKEN | mkdocs is in requirements-docs.txt, as a part of mkdocs-material. |
| pyodide/pyodide | BROKEN | Its tests need a build that the check could not follow. |
| redphx/better-xcloud | BROKEN | The missing file is made by build.ts. It is not forgotten. |
| microsoft/generative-ai-with-javascript | BROKEN | A folder with packages of its own was not installed, and the fix would add node_modules to git. |
| snoopysecurity/dvws-node | BROKEN | Its tests talk to the running program, as test/README.md says. |
| kiegroup/optaplanner | WORKS | 473 tests failed. The same mistake. |
| antoyo/relm | BROKEN | One test needs a screen, which its own CI has. |
| zherczeg/sljit | BROKEN | A job for another processor was followed, and the package named in the fix does not exist. |
| AllenDowney/ThinkPython | BROKEN | The notebook downloads the missing module itself, and the notebooks are made for Colab. |
| Ming-er/LGC-SED | BROKEN | The README says that the environment is that of another project. |
| niveshdandyan/happycapy-browser-agent | BROKEN | setup.sh installs the packages. |
| threefish/XJ-Rule | WORKS | 48 of 1,402 tests failed. One module without tests hid the failures of the others. |
| Cryptodev0124/GSOI-presale | BROKEN | The README uses yarn, and the check used npm. |
| BlueEagle421/GlittertechExpansion | BROKEN | A mod for a game: it needs the files of that game. |

Most wrong BROKEN verdicts have one thing in common: the check used the usual command for a
language, and the project knew better. Since then, such a guess is no longer a proof. If the
project's own steps could not be followed, the verdict is COULDN'T TELL.

### Second run on the held-out list, 26 December 2026

The same 100 projects, after the mistakes above were worked on. This tool had learned from
these projects, so the numbers show that the changes help, and **not** how good it is with new
ones. For that, [fresh.tsv](fresh.tsv) was drawn.

| | Projects | Right | Wrong |
| --- | ---: | ---: | ---: |
| WORKS | 53 | 52 | 1 |
| BROKEN | 28 | 21 | 7 |
| COULDN'T TELL | 19 | | |

81 of 100 got an answer, and 73 of these 81 were right. All verdicts:
[results/held-out-2.tsv](results/held-out-2.tsv), the hand-check:
[results/held-out-2-checked.tsv](results/held-out-2-checked.tsv). The misses:

| Project | Verdict | What was wrong |
| --- | --- | --- |
| microsoft/generative-ai-with-javascript | BROKEN | Two more folders with packages of their own were not installed. |
| snoopysecurity/dvws-node | BROKEN | Its tests talk to the running program, as test/README.md says. |
| a616567126/GPT-WEB-JAVA | BROKEN | A badge in the README names Java 8, and with an old Java it builds. |
| AllenDowney/ThinkPython | BROKEN | Notebooks in blank/ have gaps for readers. They are not meant to run. |
| niveshdandyan/happycapy-browser-agent | BROKEN | setup.sh installs the packages, only some of them were recognised. |
| rezapaki1376/DIQ | WORKS | Its programs need packages that nobody lists. A new rule for notebooks in Colab excused them. |
| threefish/XJ-Rule | BROKEN | 48 tests do fail, but not because of a variable named JNDI. |
| Cryptodev0124/GSOI-presale | BROKEN | It cannot be installed, but because of an old node-sass and not because of a variable. |

### First run on the fresh list, 26 December 2026

100 projects that the tool had never met. **Neither goal was met.**

| | Projects | Right | Wrong |
| --- | ---: | ---: | ---: |
| WORKS | 45 | 44 | 1 |
| BROKEN | 33 | 17 | 16 |
| COULDN'T TELL | 22 | | |

78 of 100 got an answer, and 61 of these 78 were right. A WORKS could be trusted, and a BROKEN
could not. stretchr/testify was rightly called WORKS, but with the words "12 of 484 tests fail",
which was not true.

All verdicts: [results/fresh-1.tsv](results/fresh-1.tsv), the hand-check:
[results/fresh-1-checked.tsv](results/fresh-1-checked.tsv). The misses:

| Project | Verdict | What was wrong |
| --- | --- | --- |
| rasbt/python-machine-learning-book | WORKS | Nothing was run at all, and its 22 notebooks were left out. |
| distrochooser/distrochooser | BROKEN | doc/SETUP.md tells people to run yarn sdk-build first. That makes the missing folder. |
| d8ahazard/sd_dreambooth_extension | BROKEN | It is an extension of the Stable Diffusion web UI, as the README says, and runs inside it. |
| mps-youtube/yewtube | BROKEN | One test needs dbus-python, which PyPI has. The verdict said that no such package exists. |
| NLP-LOVE/Introduction-NLP | BROKEN | Chapter 1 tells people to run pip install pyhanlp. Only the README was read. |
| geoalchemy/geoalchemy2 | BROKEN | The tests talk to six databases, and the driver of one of them was not found. |
| crytic/slither | BROKEN | The tests need the program vyper, which its CI installs. One file could not be loaded, and 7,280 tests were not run. |
| c15t/c15t | BROKEN | Another step of the same workflow makes the missing file. |
| rgthree/rgthree-comfy | BROKEN | People copy this add-on into ComfyUI. Its built files are in the repository. |
| apache/flink-playgrounds | BROKEN | It runs in Docker, as the README says. The named package is not the reason. |
| brenocq/implot3d | BROKEN | It is an add-on for Dear ImGui, as the README says. It is not built without it. |
| solvespace/solvespace | BROKEN | It brings its own copy of Eigen. CMake only warned about it. |
| YueJiang-nj/EyeFormer-UIST2024 | BROKEN | The README lists other steps and tells people not to install from this requirements.txt. |
| stef4java/pi-backend | BROKEN | Its tests need MongoDB, MySQL and Redis, as the README says. |
| Lautaro-Pietnechuk/Sistema-Contable-SA | BROKEN | Its test needs PostgreSQL. The verdict only guessed that something had to be started. |
| Kirtmuna/AppleExtended | BROKEN | Its workflow names Java 25, and with that it builds. |
| joshuapassos/dbranch-poc | BROKEN | It cannot be built, but because of the library libclang and not because of a variable. |

Two rules came out of this. When half of the tests or more fail and nothing explains it, the
verdict is now COULDN'T TELL: in a project that is alive, that means that something around the
tests is missing. And more places count as documentation, such as a chapter of a book, a Makefile
or the workflow of the project. Both make the tool say less, and what it says is more often true.
