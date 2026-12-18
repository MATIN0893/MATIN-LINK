# AGENTS

## Working constraints
- Keep every source, test, build, and generated artifact under the project workspace.
- Never modify the host outside this workspace except when running an explicitly approved installer/build action.
- The MATIN Core never contains provider-specific AI API integrations or cloud API keys.
- All file operations must stay inside configured allowed roots.
- Destructive operations require explicit confirmation and are disabled by default.

## Architecture boundaries
- `core/` owns tool implementations and orchestration.
- `security/` owns authorization, path validation, confirmations, and redaction.
- `storage/` owns SQLite persistence.
- `api/` and `mcp/` are transport adapters only.
- `gui/` owns presentation and starts/stops the local transport.
- `tools/` contains reusable operational managers.

## Coding rules
- Return structured results from every tool.
- Apply timeouts and output limits to subprocesses.
- Reject symlinks that escape allowed roots.
- Log only redacted operation metadata, never secrets or command environment variables.
- Add focused tests with temporary directories for every new behavior.
