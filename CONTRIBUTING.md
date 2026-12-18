# Contributing

Thanks for helping improve MATIN Desktop Commander. Contributions should
preserve the local-first security boundary and existing CoreEngine/MCP
behavior unless a change explicitly targets them.

## Development setup

Requirements: Windows 10/11 x64, Python 3.12, and Git.

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
.\.venv\Scripts\python.exe -m pytest
```

## Before proposing a change

- Keep changes focused and follow existing module boundaries: `core/` for
  tools/orchestration, `security/` for authorization and path validation,
  `storage/` for persistence, `api/` and `mcp_server.py` for transports, and
  `gui/` for presentation.
- Add focused tests for new behavior, including negative/security cases and
  temporary-directory coverage where applicable.
- Do not add tokens, passwords, credentials, personal paths, user databases,
  or generated runtime settings to source control.
- Preserve loopback-only local API binding, explicit opt-in for remote command
  and file-write features, and per-operation timeout/output limits.
- Update user-facing documentation when behavior, configuration, or supported
  requirements change.
- Run relevant tests and report the exact command and outcome. Do not claim
  support for a client, operating-system build, or installer that was not
  tested.

## Pull requests

Describe the user impact, implementation boundaries, tests run, and remaining
limitations. Include screenshots only when they contain no private data,
tokens, local paths, or real connection identifiers.

## Security reports

Report suspected vulnerabilities privately to the project maintainers instead
of publishing exploit details or credentials in a public issue.
