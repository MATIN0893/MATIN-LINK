# Security

## Important limitations

MATIN is a local computer-tools gateway, not an operating-system sandbox.
File changes require local GUI approval. Arbitrary PowerShell, CMD, Python
code, external-command, and test execution are disabled until reliable
operating-system-level isolation is implemented. Connect only clients and
operators you trust.

The project is at version 0.1.0. Its tests exercise specific behavior, but do
not constitute a security certification or guarantee that every deployment is
secure.

## Local API and credentials

- The desktop API binds to `127.0.0.1` and uses a random Bearer token.
- `GET /health` is unauthenticated. The other documented local REST and
  Streamable HTTP endpoints require the Bearer token.
- MCP Streamable HTTP validates any supplied `Origin`; for a reverse proxy,
  add only the exact MCP client origins to `MATIN_MCP_ALLOWED_ORIGINS`. The
  server does not trust forwarded headers. The MCP endpoint supports POST and
  returns 405 for GET because it does not offer an SSE stream.
- The token is saved in
  `%LOCALAPPDATA%\MATIN DESKTOP COMMANDER\settings.json` protected with
  current-user Windows DPAPI. Existing plaintext settings are upgraded on the
  next successful app start. DPAPI does not protect against malware running as
  the same Windows user; keep backups private and do not publish, screenshot,
  or paste the token into shared client configuration.
- The desktop GUI does not display the token. Use an MCP client's secure
  credential storage when configuring authenticated HTTP.
- The Bearer token is reusable and replayable until rotated. It is not a
  one-time credential or bound to a specific client. Rotate it after suspected
  exposure and stop any tunnel that was using it.
- The local stdio server has no separate HTTP token: the client that launches
  the process is trusted to communicate with it. File mutations fail closed
  in stdio mode because no local GUI confirmation is available.
- Loopback binding does not protect against untrusted software already running
  as the same user. Do not expose the API through an untrusted proxy, port
  forward, or network interface. Only use the explicitly managed HTTPS tunnel
  documented below for optional remote access.

## Files and commands

- File APIs validate paths against configured allowed roots, reject symbolic
  links, junctions, UNC paths and Windows alternate data streams, limit file
  sizes, and reject a small fixed set of sensitive filenames. This is not a
  general secret scanner and should not be treated as one.
- File hard links with more than one filesystem link are rejected because a
  link can refer to an object also reachable outside an allowed root.
- File deletion is not exposed as a CoreEngine tool. Overwrites through the
  supported write, copy, and move tools, as well as file creation, directory
  creation, and project creation, require a fresh explicit local confirmation.
  Confirmation is not cached or replayable. If the GUI or callback is
  unavailable, these operations fail closed over every transport.
- `write_file` creates new files exclusively and checks an existing target's
  identity, metadata, and content against the state presented for approval.
  Before a file is read, written, or searched, its opened handle is checked
  against the validated path and allowed roots. Searching file contents skips
  files rejected by the path security policy.
- Audit entries contain timestamp, tool, action type, working directory,
  allowed/success status, result, exit code, duration, and confirmation
  outcome. Command text, file contents, and Bearer tokens are not recorded.
  Working directories can contain private local paths; redact audit exports.
- Process termination is disabled by default and requires local confirmation
  when enabled.
- Arbitrary command and test tools remain discoverable for contract
  compatibility but return a structured disabled result and do not launch a
  process. GUI confirmation, timeouts, and output bounds are not isolation.
- Fixed Git status queries have timeouts and capture a bounded amount of
  combined stdout/stderr while draining pipes. Python version/package
  inventory is collected in-process rather than by launching Python or pip.
- Subprocess timeout values are capped at 300 seconds and captured stdout plus
  stderr at 1,000,000 bytes. HTTP request bodies are capped at 32 MiB, small
  Relay authentication/form endpoints at 64 KiB, and MCP stdio lines at
  32 MiB. At most eight body-bearing HTTP requests are processed concurrently
  per app instance.
- Path validation does not use handle-relative, atomic Windows file APIs.
  Concurrent filesystem changes can still create time-of-check/time-of-use
  races; this is a residual risk, not a confinement guarantee.

## HTTPS Tunnel

- The optional `matin_commander.remote.tunnel` helper must be run explicitly;
  MATIN never starts a public tunnel automatically.
- It launches Cloudflare Quick Tunnel with the fixed loopback target
  `http://127.0.0.1:<port>`. It does not open Windows Firewall or bind MATIN to
  a network interface.
- The helper checks an invalid Bearer token is rejected, then checks the
  authenticated MCP initialize/notification/list/call flow before starting.
  Tunnel process state and logs are kept under the project `build` directory.
- The quick-tunnel HTTPS address is public and temporary. Bearer authentication
  remains mandatory. Anyone possessing that token can call the API until it is
  rotated; tunnel traffic is relayed by Cloudflare. Only run the tunnel while
  needed and stop it explicitly.
- MCP tool calls continue through `CoreEngine` and `SecurityManager`. Arbitrary
  terminal and test execution is disabled; file changes require local GUI
  approval and remain constrained by allowed roots.

## Remote Relay

- The Relay is optional, separate software that the operator must host and
  secure; MATIN does not operate a hosted service.
- The Local Agent connects outbound to the Relay. The local API token is not
  sent to it; the Relay device credential is distinct and stored through the
  Windows credential store.
- Non-loopback Relay URLs require HTTPS/WSS. Use a properly configured TLS
  reverse proxy with WebSocket support; do not expose plain HTTP publicly.
- Remote file changes have a separate opt-in and are disabled by default;
  enabling them still requires local GUI approval. Remote terminal tools
  remain disabled by the CoreEngine policy. Remote process termination and
  overwrites are not offered.
- Relay deployment adds operational responsibilities: protect its database,
  credentials, backups, TLS configuration, and account lifecycle.
- The self-hosted Relay does not currently implement per-account login rate
  limiting across multiple worker processes. Each process limits account
  creation requests and failed login/authentication attempts to five per source
  address per 60 seconds, and has a separate 600-attempt-per-minute
  process-wide ceiling. Repeated rate-limit audit records are coalesced.
  Relay WebSocket messages are limited to 32 MiB by its Uvicorn runner and
  checked again by the broker.
- These in-process Relay limits are not a substitute for reverse-proxy limits:
  the Relay does not trust forwarded client-IP headers, and multiple workers
  have independent counters. The bundled runner caps concurrent connections;
  other ASGI runners must configure equivalent WebSocket and concurrency
  limits. Configure trusted-edge request, connection, and rate limits before
  any public deployment.

## Windows execution isolation research

- Windows Sandbox is a disposable hypervisor-isolated Windows environment
  available on supported Windows editions, but it is a separate VM workflow,
  not a drop-in per-tool process launcher with controlled file handoff.
- Windows Job Objects can group processes and enforce resource/lifetime
  limits; they do not by themselves restrict filesystem or network access.
- Restricted tokens and AppContainer-style isolation require a complete,
  tested broker/ACL policy for each process and its descendants. This project
  has not implemented or validated that design.
- Arbitrary command, Python, and test execution therefore remains disabled.
  Timeouts and output caps are resource controls, not OS-level isolation.
- References: [Windows Sandbox](https://learn.microsoft.com/en-us/windows/security/application-security/application-isolation/windows-sandbox/)
  and [Windows Job Objects](https://learn.microsoft.com/en-us/windows/win32/procthread/job-objects).

## Safe handling

- Never commit `settings.json`, `remote.json`, SQLite databases, pairing codes,
  tokens, passwords, private keys, or production Relay configuration.
- Keep screenshots and logs free of credentials, personal paths, and private
  connection details.
- Verify release ZIP hashes before execution. Current release executables are
  not digitally signed.
- If you believe you found a security issue, do not post exploit details or
  credentials publicly. Contact the project maintainers through a private
  channel before coordinated disclosure.
