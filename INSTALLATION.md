# Installation

## Windows requirements

- Windows 10 or 11, 64-bit.
- **Portable package:** no separate Python install is required.
- **Source install:** Python 3.12 (the supported project range is
  `>=3.12,<3.13`) and Git are recommended.
- A compatible MCP client is required to use MATIN's MCP tools.

The existing portable executable is a PyInstaller one-file GUI build. It is
not digitally signed; Windows SmartScreen or endpoint protection may display
a warning. The local package currently predates the security hardening work
and has not been rebuilt; do not treat it as the hardened release. A new
verified package is required before publication.

## Portable application

1. Download the hardened `MATIN-Desktop-Commander` package from the project's
   GitHub Releases page only after a new package has been built and published.
2. Extract the archive to a folder you can write to.
3. Double-click `MATIN-START.bat` or `MATIN-LAUNCHER.bat`.

The app runs for the current Windows user and does not require administrator
rights. `INSTALL_AND_START.ps1` copies the executable under the current user's
`%LOCALAPPDATA%\Programs` directory, creates Start Menu and Desktop shortcuts,
and launches it. It does not change the system Execution Policy.

To check the local API after the app starts:

```powershell
Invoke-RestMethod -Uri 'http://127.0.0.1:8765/health'
```

The API health endpoint returns status and version information. Other local
API/MCP HTTP endpoints require the Bearer token stored in
`%LOCALAPPDATA%\MATIN DESKTOP COMMANDER\settings.json`. New settings protect
the token with Windows DPAPI for the current Windows user. An existing
plaintext token is migrated when the app next starts successfully. DPAPI does
not protect against malware running as the same user; use the MCP client's
secure credential store and keep backups private.

Closing the main window minimizes MATIN to the notification area. To stop the
server and application, use **Quit** from the MATIN tray menu.

To uninstall a portable per-user copy, quit MATIN and run the package's
`UNINSTALL.ps1`. It removes the installed executable and the MATIN shortcuts,
but preserves settings, the local API token, audit database, and remote
connection data. The script does not remove other files from the install
directory.

## Install from source

From the project root:

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
```

Start the desktop application:

```powershell
.\.venv\Scripts\python.exe -m matin_commander
```

Start the terminal launcher instead:

```powershell
.\.venv\Scripts\python.exe -m matin_commander.launcher
```

The repository's `MATIN-LAUNCHER.bat` locates its own directory. In a source
checkout it requires Python 3.12 and the project dependencies; it does not
install Python or packages automatically.

## Connect an MCP client

### stdio

Install MATIN into the same Python environment that the MCP client will use.
Configure the client to run:

```text
<path-to-python.exe> -m matin_commander.mcp_server
```

Use the project root as the working directory if the package is not installed
into that environment. Stdio MCP is a separate process and does not start the
desktop GUI or its local HTTP server. Client configuration formats vary; see
[AI_INTEGRATION.md](AI_INTEGRATION.md).

### Local Streamable HTTP

Start the desktop app and configure an MCP client for:

```text
http://127.0.0.1:8765/mcp/streamable
```

The client must send `Authorization: Bearer <local-token>` and accept JSON and
event-stream responses. Retrieve the token locally and place it in the
client's secure credential store. Do not copy it into a shared file, terminal
transcript, issue, or screenshot.

### Remote Streamable HTTP through an HTTPS tunnel

The API remains on `127.0.0.1`; do not configure a public listen address or
open Windows Firewall. Install `cloudflared` separately, start MATIN, and run
these explicit commands from the project root:

```powershell
.\.venv\Scripts\python.exe -m matin_commander.remote.tunnel check
.\.venv\Scripts\python.exe -m matin_commander.remote.tunnel start --port 8765
```

The helper requests the Bearer token through hidden console input and validates
authorization plus MCP initialize, notification, tools/list, and tools/call
before opening the tunnel. It never starts a tunnel automatically. Use the
temporary HTTPS URL it prints with `/mcp/streamable`; `status` and `stop`
manage only the process it started:

```powershell
.\.venv\Scripts\python.exe -m matin_commander.remote.tunnel status
.\.venv\Scripts\python.exe -m matin_commander.remote.tunnel stop
```

For any client that sends an `Origin` header, configure the exact allowed
client origin in `MATIN_MCP_ALLOWED_ORIGINS` before starting MATIN. See
[AI_INTEGRATION.md](AI_INTEGRATION.md) for ChatGPT setup, secure token handling,
reverse-proxy requirements, and troubleshooting.

### Remote MCP through a self-hosted Relay

Remote access is optional and requires a separately operated Relay. See
[AI_INTEGRATION.md](AI_INTEGRATION.md) and [ARCHITECTURE.md](ARCHITECTURE.md).
For any non-loopback deployment, the operator must configure HTTPS/WSS
termination, persistent storage, and ongoing maintenance. MATIN does not
provide a hosted Relay.

## Build a Windows executable

Build on Windows with Python 3.12 and the development dependencies installed:

```powershell
.\.venv\Scripts\python.exe -m PyInstaller --noconfirm --workpath build\release-work --distpath dist\release-build matin_commander.spec
```

The project also includes `installer/matin.iss`, an Inno Setup source for a
per-user installer. Compile it from the project root when Inno Setup is
installed:

```powershell
iscc installer\matin.iss
```

The Setup.exe installer has not been compiled for this release preparation
because `ISCC.exe` was unavailable. Do not advertise a Setup.exe download
until the installer is compiled and tested.
