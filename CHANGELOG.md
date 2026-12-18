# Changelog

## Unreleased

- Added bounded HTTP request bodies and Relay login/account-creation throttles.
- Protected newly saved local API tokens with current-user Windows DPAPI and
  added migration support for legacy settings.
- Added size bounds for MCP stdio and Relay WebSocket messages, plus a bounded
  number of concurrent HTTP body requests.
- Kept arbitrary command and test execution disabled; no OS sandbox is claimed.
- Added the MATIN LINK V1 requirements baseline.

## Unreleased — security hardening

- Require fresh GUI confirmation for every file mutation; fail closed when no
  GUI confirmation callback is available.
- Disable arbitrary command, Python-code, and test execution until
  operating-system-level isolation is implemented.
- Reject UNC, alternate data stream, symbolic-link, and junction paths and
  bound captured subprocess output while it is being read.
- Extend the local audit schema with action, working directory, outcome, exit
  code, duration, and confirmation status without recording command contents.
- Preserve the existing 35-tool MCP catalogue and protocol endpoints.

## 0.1.0 — initial release candidate

- Added the local MATIN Core with 35 computer, file, command, Git, Python,
  process, and project MCP tools.
- Added a PySide6 desktop application, local REST API, MCP stdio transport,
  and local Streamable HTTP endpoint.
- Added local allowed-root path validation, audit storage, and explicit
  confirmation paths for selected sensitive operations.
- Added optional self-hosted Relay and outbound device connectivity with
  separate remote terminal and file-change policies.
- Added a portable Windows x64 package and per-user PowerShell install and
  uninstall scripts.
- Added PyInstaller and Inno Setup build sources. The Inno Setup compiler was
  unavailable during this release preparation, so no Setup.exe is included.
- Added Windows launch scripts, installation instructions, and MCP client
  integration documentation.

See [RELEASE_NOTES.md](RELEASE_NOTES.md) for the prepared portable artifact and
known release limitations.
