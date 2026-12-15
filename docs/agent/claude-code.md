# Using ThermalFEA studies from Claude Code (external MCP client)

ThermalFEA ships a local MCP server, `thermalfea-mcp`. It is also available as
`thermalfea mcp ...` and as `python -m thermalfea.agent.mcp_server`. It speaks stdio JSON-RPC
and negotiates protocol revisions `2025-06-18`, `2025-03-26` and `2024-11-05`. It needs no
extra package.

## Choose a mode

| You want to | Arguments |
|---|---|
| Start a new headless study | `--new D:/studies/cooler.tfstudy --title "Cooler limit"` |
| Work headlessly on a saved study | `--study D:/studies/cooler.tfstudy` |
| Work through the open desktop | In ThermalFEA choose **Study > Allow external assistants to attach**, then use `--study D:/studies/cooler.tfstudy --attach` |
| Work on an isolated copy while the desktop holds the study | `--study D:/studies/cooler.tfstudy --copy D:/studies/cooler-copy.tfstudy` |

## Configuration (`.mcp.json` in your project, or `claude mcp add`)

```json
{"mcpServers": {"thermalfea": {"type": "stdio",
  "command": "C:/path/to/venv/Scripts/thermalfea-mcp.exe",
  "args": ["--study", "D:/studies/cooler.tfstudy", "--attach"],
  "env": {"OMP_NUM_THREADS": "1"}}}}
```

For the frozen Windows build, use `C:/Program Files/ThermalFEA/thermalfea-cli.exe` as the
command, with `"args": ["mcp", "--study", ...]`.

## Trust boundary

Claude Code has its own shell, file and network permissions. For engineering work, allow
only the ThermalFEA tools:

```text
claude --mcp-config .mcp.json --strict-mcp-config --allowedTools "mcp__thermalfea"
```

ThermalFEA enforces its own rules whatever the client:

- The agent can propose changes but cannot approve them.
- Consequential choices wait for you, in the desktop, through `thermalfea-study` or through
  the client's elicitation form if it supports one.
- Every change carries the model revision and an operation id.
- The study, run and verdict records do not depend on the conversation.

ThermalFEA does not control what the external client writes in its replies. Check every
numerical claim against the study's verdict table.

## Approving from a terminal (headless)

```text
thermalfea-study D:/studies/cooler.tfstudy proposals
thermalfea-study D:/studies/cooler.tfstudy approve prop-1a2b3c4d
thermalfea-study D:/studies/cooler.tfstudy answer dec-9f8e7d6c --candidate joint_2
thermalfea-study D:/studies/cooler.tfstudy envelope --param m_oil=0.001:0.004 --max-solves 40
```

## Verified

On 2026-12-15, Claude Code 2.1.330 started the server from such a configuration, negotiated
the protocol and called `get_study_status`, which returned all 45 operations. Claude Code reported a cost of
USD 0.18 for that session.
