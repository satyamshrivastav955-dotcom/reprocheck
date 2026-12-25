# For coding agents

An agent creates files, installs packages and sets variables until the tests pass. Then it says that
the project works. It works *there*: in a folder with files that nobody committed and packages that
nobody declared. With this MCP server the agent can check what another person would get.

## Install

Claude Code:

```sh
claude mcp add worksthere -- uvx --from "worksthere[mcp]" worksthere-mcp --root .
```

Other programs take a configuration like this one:

```json
{
  "mcpServers": {
    "worksthere": {
      "command": "uvx",
      "args": ["--from", "worksthere[mcp]", "worksthere-mcp", "--root", "/path/to/your/projects"]
    }
  }
}
```

## Tools

| Tool | What it does |
| --- | --- |
| `check_project` | Installs, builds and tests a clean copy, and returns the verdict, the causes and the repairs that worked |
| `plan_check` | Shows the commands and where they come from. Runs nothing. |
| `read_log` | The last lines of what the project's commands printed |

The answer of `check_project` has the same form as `worksthere --json`:
[check-v1.json](../schemas/check-v1.json).

## What an agent may do

The person who starts the server decides. An agent cannot change it.

| Option | Meaning |
| --- | --- |
| `--root DIR` | Only projects in this folder. Can be given several times. The default is the current folder. |
| `--allow-local` | Checks may also run on this computer, not only in a container |
| `--allow-links` | Checks may download and run somebody else's project, in a container |
| `--compare-builds` | Adds the tools that [compare two builds](compare/README.md) |
| `--allow-execution` | Lets those tools run builds, not only plan them |

## Without MCP

`worksthere --json` works in every agent that can use a terminal. Add a line to `AGENTS.md` or
`CLAUDE.md`:

```markdown
Before you say that the project works, run `git add` for new files and then `worksthere --json`.
"broken" lists what other people would miss. "unknown" means that nothing was learned: say so.
```
