# AI Client Integration

MATIN provides three distinct connection patterns. Choose one supported by the
specific MCP client and version you use:

1. Local MCP over stdio (separate child process).
2. Authenticated local Streamable HTTP (desktop app must be running).
3. Optional direct remote MCP through an explicitly started HTTPS tunnel.
4. Optional remote MCP through an operator-managed MATIN Relay.

Client support and configuration syntax vary. The examples below describe the
protocol/entry point; they are not a compatibility certification for every
client release. MATIN implements stateless Streamable HTTP without server-
initiated SSE or session IDs. It supports protocol versions `2025-11-25`,
`2025-06-18`, and `2025-03-26`; GET returns 405 as permitted when the server
does not offer a server-to-client event stream.

## Local stdio server

Install the project in the Python environment that your MCP client will run:

```powershell
py -3.12 -m pip install -e .
```

Configure the MCP client to launch the same Python environment with:

```text
<path-to-python.exe> -m matin_commander.mcp_server
```

Set the project root as the working directory if the package is not otherwise
installed. The process exchanges newline-delimited JSON-RPC over stdin/stdout.
Do not treat `MATIN-LAUNCHER.bat` as an MCP stdio command: that launcher starts
the terminal menu or desktop application.

The client process can call the local 35-tool CoreEngine catalogue. Since stdio
does not use the HTTP Bearer token, only configure clients you trust. Terminal
and test-running tools are denied in stdio mode. File mutations also fail
closed because this standalone server has no local GUI confirmation callback.
Use local Streamable HTTP when the client needs GUI-confirmed file changes.

## Local Streamable HTTP

Start the MATIN desktop application. Configure the client for:

```text
http://127.0.0.1:8765/mcp/streamable
```

Send `Authorization: Bearer <local-token>`. The random token is stored in
`%LOCALAPPDATA%\MATIN DESKTOP COMMANDER\settings.json` protected with
current-user Windows DPAPI. Legacy plaintext settings are upgraded on the
next successful app start. DPAPI protects the file at rest from other Windows
accounts but not from malware running as the same user. Use the client's
secure credential store; do not put the token in shared configuration,
terminal transcripts, or support requests.

This is the supported local route for clients that need file mutations: keep
the MATIN desktop app running so each mutation can receive local GUI
confirmation. Client-specific configuration still depends on whether MATIN
CODER supports Streamable HTTP and Bearer credentials; this project does not
include a MATIN CODER-specific client configuration.

The endpoint is loopback-only and requires the client to accept JSON and
event-stream response types. `GET /health` is unauthenticated and can be used
to check whether the local service is up; other documented local routes
require authorization. File mutations require a fresh local GUI approval.
Arbitrary command and test execution tools remain disabled on HTTP as well as
stdio and Relay transports until OS-level isolation exists.

## Remote MCP over an HTTPS tunnel

This is a direct HTTPS reverse tunnel to the local Streamable HTTP endpoint,
not the separate MATIN Relay. The MATIN server remains bound to
`127.0.0.1:8765`; do not change it to `0.0.0.0`, create a router port-forward,
or open Windows Firewall for this setup.

The optional helper uses Cloudflare Quick Tunnels. Install `cloudflared`
separately from Cloudflare and make sure it is on `PATH`. Start the MATIN
desktop application first, then, from the project root, run:

```powershell
.\.venv\Scripts\python.exe -m matin_commander.remote.tunnel check
.\.venv\Scripts\python.exe -m matin_commander.remote.tunnel start --port 8765
```

By default, both commands ask for the local Bearer token using hidden console
input; the token is not an argument, printed, or written to tunnel state.
`--use-local-token` instead reads and decrypts the local token for the current
Windows user without displaying it. `check` verifies
that a random invalid token receives HTTP 401, then tests authenticated
`initialize`, `notifications/initialized`, `tools/list`, and a harmless
`computer_status` tool call. `start` repeats these checks before launching
`cloudflared` with the fixed target
`http://127.0.0.1:<port>`. It is an explicit action and is never started by
MATIN automatically.

On the same Windows account that runs MATIN, the local encrypted token can be
loaded without displaying or typing it by adding `--use-local-token` to either
`check` or `start`.

The helper writes its process identity and Cloudflare output under
`build\remote-mcp-tunnel\`. Read the temporary `https://...trycloudflare.com`
address from the start output or log and use:

```text
https://<tunnel-host>/mcp/streamable
```

Check and stop the managed tunnel explicitly:

```powershell
.\.venv\Scripts\python.exe -m matin_commander.remote.tunnel status
.\.venv\Scripts\python.exe -m matin_commander.remote.tunnel check --endpoint https://<tunnel-host>/mcp/streamable
.\.venv\Scripts\python.exe -m matin_commander.remote.tunnel stop
```

`stop` terminates only the `cloudflared` PID recorded by this helper after
checking its executable, command line, and process creation time. The quick
tunnel address is temporary; the `check` command must be given the current URL.
Stopping the tunnel does not stop MATIN's local server. To disable remote
access, stop the tunnel and remove/disable the ChatGPT connection. Quit MATIN
as well if local access should stop.

### Origin validation and reverse proxies

Every MCP request still requires the Bearer token. When an `Origin` header is
present, the server accepts only the request's own origin or an exact origin
listed in `MATIN_MCP_ALLOWED_ORIGINS`. For example, if the client actually
sends `Origin: https://chatgpt.com`, set this variable before starting MATIN:

```powershell
$env:MATIN_MCP_ALLOWED_ORIGINS = 'https://chatgpt.com'
.\.venv\Scripts\python.exe -m matin_commander
```

Use the exact origin(s) observed for the MCP client; do not use `*`, paths, or
guess a value. Requests without an `Origin` header remain supported for
non-browser MCP clients. For another HTTPS reverse proxy, terminate TLS at the
proxy, forward the unchanged `/mcp/streamable` path and HTTP headers/body to
`http://127.0.0.1:8765`, and add only the actual client Origin values to the
allowlist. MATIN does not trust `X-Forwarded-*` headers to authorize a request.
The proxy must not strip the `Authorization`, `Accept`, `Content-Type`, or
`MCP-Protocol-Version` headers.

### ChatGPT custom MCP connection

Use the ChatGPT custom MCP/app connection flow available to your account or
workspace. Current account plans and workspace policies may restrict who can
create a connection; follow the current ChatGPT UI (Developer Mode or the
custom MCP server/app flow) and supply the HTTPS endpoint above. Configure the
local token as a Bearer credential in ChatGPT's secure authentication fields,
if that option is available. Never put it in a shared config, URL, source file,
or prompt. If the ChatGPT connection only supports OAuth for this server, this
project does not implement an OAuth authorization server; do not disable
MATIN's Bearer authentication to work around that limitation. Prefer an
OpenAI Secure MCP Tunnel when offered for the account, because it avoids
publishing a general public quick-tunnel URL.

See the current [ChatGPT custom MCP connection instructions](https://help.openai.com/en/articles/12584461-connecting-custom-mcp-servers-in-chatgpt)
and [MCP transport specification](https://modelcontextprotocol.io/specification/2025-11-25/basic/transports).
OpenAI's current help describes custom MCP connections for Business and
Enterprise/Edu workspaces; check the linked requirements and your workspace
permissions rather than assuming Developer Mode is available on every plan.

MATIN's token is a reusable bearer credential, not a one-time or
sender-constrained token. Anyone who obtains it can replay it until it is
rotated. Keep `settings.json` and its backups private, use HTTPS only
off-loopback, rotate the token after suspected exposure, and stop the tunnel
when not in use. The VS Code launcher decrypts the token for the current
Windows user and passes it through the launched process environment; it does
not print the token. Never copy a protected-token blob between Windows
accounts.

File mutations require a fresh local GUI confirmation; remote approval and
tunnel authentication do not replace it. Arbitrary command and test tools
remain disabled, because GUI confirmation is not execution isolation.

## Self-hosted Relay and remote MCP

MATIN does not host a Relay. The operator must install/run the separate Relay,
provision accounts and persistent storage, and secure it. Non-loopback use
requires public HTTPS and WSS termination through a properly configured TLS
reverse proxy with WebSocket support. Do not expose a plain HTTP Relay to the
Internet.

Pair the desktop device through its **Remote Connection** page using the
operator's Relay URL and one-time pairing code. The Relay device credential is
stored through the Windows credential store and is distinct from the local API
token. The desktop agent initiates an outbound WebSocket connection; no
incoming Windows port is required.

The remote MCP endpoint is:

```text
https://<relay-host>/mcp/<device-id>
```

The Relay uses OAuth Authorization Code + PKCE and checks the authenticated
account's device ownership. Login and account-creation attempts are limited
per source address in each Relay process. For multi-worker or reverse-proxy
deployments, configure additional rate limits at the trusted edge; MATIN does
not trust forwarded client-IP headers. HTTP request and WebSocket message
limits are also enforced. Exact OAuth registration, browser authorization,
and credential configuration vary by MCP client and should be tested with
that client version.

Remote file changes have a separate local opt-in and still require a fresh
local GUI confirmation. Arbitrary command and test execution remains disabled
by CoreEngine policy, even if the remote terminal option is enabled. No OS
execution sandbox is implemented. Remote process termination and overwrites
are not offered.

## Client compatibility

The project tests its MCP protocol handling and tool catalogue internally.
That does not certify third-party client UX, OAuth behavior, app-directory
availability, or service-provider policies. No hosted Relay, ChatGPT
connector, or ChatGPT plan compatibility is promised.
