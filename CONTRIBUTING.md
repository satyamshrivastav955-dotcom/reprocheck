# Contributing

## A wrong answer is the most useful report

If the check calls a working project broken, or misses why a project fails, please
[open an issue](https://github.com/satyamshrivastav955-dotcom/worksthere/issues/new) with the link to the project and what
`worksthere log` printed. If the project is private, the lines around the error are enough.

## Set up

You need [uv](https://docs.astral.sh/uv/) and git.

```sh
uv sync --locked --dev
uv run pytest -n 4             # unit tests; no containers needed
uv run ruff check src tests
uv run ruff format --check src tests
uv run mypy src
```

The tests with real containers need Docker. Choose the groups that you want:

```sh
WORKSTHERE_CONTAINERS=python,node uv run pytest tests/containers -n 4
```

GitHub runs all of them for every pull request.

## Add a reason

1. Put the message of a real failure into `tests/unit/test_trial_causes.py`, with the answer you want.
2. Write the rule in `causes.py`, `packages.py`, `changes.py` or `cells.py` of `src/worksthere/trial/`.
   A rule has to prove its answer from the project's files. If it cannot, it says nothing.
3. Add the reason to [docs/causes.md](docs/causes.md). A test reminds you.
4. If a container can show it, add a small project to `tests/containers/samples.py`.

## Rules of the house

- COULDN'T TELL is a good answer. A wrong BROKEN is the worst one.
- The base package has no dependencies.
- Nothing is sent anywhere.
- Never run a stranger's project outside a container, not even in a test.

## Publish a version

See [docs/releasing.md](docs/releasing.md).
