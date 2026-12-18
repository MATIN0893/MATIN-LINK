# MATIN Desktop Commander

**A local-first Windows gateway for AI clients**  
**Version 0.1.0 · Windows 10/11 x64 · Python 3.12 for source installs**

MATIN Desktop Commander exposes a local computer-tools engine to compatible AI
clients through MCP. It includes a PySide6 desktop app, a loopback-only REST
API, an MCP stdio server, and an optional self-hosted remote relay.

> **Security mode:** file changes require an explicit local GUI approval.
> Arbitrary PowerShell, CMD, Python-code, external-command, and test execution
> is disabled until MATIN has operating-system-level isolation. This is not a
> sandbox; use only trusted MCP clients and Relay deployments.

## What it includes

- 35 MCP tools for computer status, files, terminal commands, Git, Python,
  processes, and project inspection. Arbitrary execution tools are currently
  disabled pending OS-level isolation; their MCP contracts are retained.
- A Windows desktop application with server controls, activity log, settings
  display, remote-device pairing, and a notification-area (system tray) menu.
- Local MCP over stdio and authenticated Streamable HTTP at
  `http://127.0.0.1:8765/mcp/streamable`.
- An opt-in HTTPS reverse-tunnel helper for direct remote MCP access. It
  forwards only to loopback and is never started automatically.
- A separate, optional self-hostable MATIN Relay for remote MCP clients. It
  requires operator-managed hosting and HTTPS/WSS outside loopback.
- A portable Windows package that does not require a separate Python install.

The GUI's Computer Status, File Access, Terminal, Git, Python & Tests,
AI Connections, and Security tabs are informational placeholders; eligible
operations are exposed through MCP/API rather than full GUI workbenches.
Arbitrary command and test execution is currently disabled.

See the complete [MCP tool catalog](MCP_TOOLS.md), [architecture](ARCHITECTURE.md),
[installation guide](INSTALLATION.md), and [security model](SECURITY.md).
The future product direction is captured in
[MATIN LINK V1 requirements](MATIN_LINK_V1_REQUIREMENTS.md); these are
requirements, not implemented product claims.

## Get the Windows portable package

Download the versioned `MATIN-Desktop-Commander-0.1.0-Windows-x64-Portable.zip`
from the project's GitHub Releases page when published. Extract it, then
double-click `MATIN-START.bat` or `MATIN-LAUNCHER.bat`. No separate Python
installation or administrator rights are required for the packaged app.

The archive contains the app and launch instructions, not user settings,
tokens, audit databases, or remote credentials. The executable is built with
PyInstaller as a one-file GUI application. See [INSTALLATION.md](INSTALLATION.md)
for source setup, MCP client configuration, API health check, and uninstall.

**Release status:** The source repository is published on GitHub; no pull
request or tagged GitHub Release has been created. The existing portable
package predates the security changes described here and has not been rebuilt;
do not publish or use it as the hardened build. The Inno Setup source exists,
but a compiled Setup.exe is not included. The executable is not code-signed.

## Run from source

Requirements: Windows 10/11 x64 and Python 3.12.

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
.\.venv\Scripts\python.exe -m matin_commander
```

To run the interactive terminal launcher instead:

```powershell
.\.venv\Scripts\python.exe -m matin_commander.launcher
```

To start the separate MCP stdio server for an MCP-capable client:

```powershell
.\.venv\Scripts\python.exe -m matin_commander.mcp_server
```

The desktop BAT launcher starts the desktop application or its interactive
launcher; it is **not** the MCP stdio server command.

## MCP connection options

### Local stdio

Configure your MCP client to start
`<python-from-the-installed-environment> -m matin_commander.mcp_server` with
the source project as its working directory. Install the project into that
same Python environment first. Client configuration formats differ; see
[AI_INTEGRATION.md](AI_INTEGRATION.md) for examples.

### Local Streamable HTTP

Run the desktop application, then configure an MCP client for
`http://127.0.0.1:8765/mcp/streamable`. The local Bearer token is protected
with current-user Windows DPAPI in `settings.json`; older plaintext settings
are migrated on the next successful app start. Use the client's secure
credential mechanism and do not paste the token into shared configuration or
publish it. Only `/health` is unauthenticated.

### Optional remote Streamable HTTP tunnel

For direct HTTPS access, install `cloudflared`, start MATIN, then run
`python -m matin_commander.remote.tunnel check` and
`python -m matin_commander.remote.tunnel start --port 8765` from the project
root. The tunnel forwards to `127.0.0.1`; it is not started automatically.
See [AI_INTEGRATION.md](AI_INTEGRATION.md) for ChatGPT configuration, Origin
allowlisting, token handling, and stop/status commands.

### Optional remote Relay

The Relay is separate self-hosted software, not a MATIN-operated cloud
service. Remote deployment requires an operator-managed public HTTPS domain,
TLS reverse proxy with WebSocket support, persistent storage, and maintenance.
The local app connects outbound over WSS. Remote file changes have a separate
local opt-in and still require GUI approval. Remote command tools remain
disabled until operating-system-level isolation is implemented.
MATIN does not host a Relay; ChatGPT custom MCP availability depends on current
account and workspace support.

## Security notes

- The desktop API binds to `127.0.0.1`; it is not intended to be exposed
  directly to a network.
- File APIs enforce configured allowed roots, reject symlinks/junctions and
  UNC paths, and require local GUI approval for every change. This path policy
  does not eliminate filesystem race conditions.
- HTTP request bodies, MCP stdio lines, subprocess timeouts, and captured
  subprocess output have fixed upper bounds. The Relay also throttles failed
  authentication attempts; use reverse-proxy controls for public deployments.
- Local API tokens are protected with current-user Windows DPAPI in settings.
  This protects at rest from other Windows accounts, not malware running as
  the same user.
- Arbitrary command and test execution tools remain in the 35-tool MCP
  catalogue for compatibility but return a safe error until OS-level
  isolation is implemented. GUI confirmation alone is not isolation.
- Process termination is disabled by default. Remote process termination and
  remote overwrites are not offered.
- Remote device credentials are stored via the Windows credential store and
  are distinct from the local API token.

Read [SECURITY.md](SECURITY.md) for limitations, safe deployment guidance, and
the reporting process.

## Development and verification

```powershell
.\.venv\Scripts\python.exe -m pytest
```

See [CONTRIBUTING.md](CONTRIBUTING.md) and [TESTING.md](TESTING.md). The
current test suite verifies core behavior, API/MCP transports, security
policies, packaging metadata, and launcher behavior; it does not certify every
Windows version, third-party MCP client, or public Relay deployment.

## Screenshots

No product screenshots are included yet. Add reviewed screenshots under
[`docs/screenshots/`](docs/screenshots/); do not include personal data, tokens,
or real connection details.

## Project documents

- [Русская версия README](README_RU.md)
- [Installation](INSTALLATION.md)
- [Security](SECURITY.md)
- [Architecture](ARCHITECTURE.md)
- [MCP tools](MCP_TOOLS.md)
- [AI client integration](AI_INTEGRATION.md)
- [Changelog](CHANGELOG.md)
- [Release notes](RELEASE_NOTES.md)
- [Contributing](CONTRIBUTING.md)

## License

The repository includes an existing [MIT License](LICENSE).
