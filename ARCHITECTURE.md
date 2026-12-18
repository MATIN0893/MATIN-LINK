# MATIN Desktop Commander Architecture

## Overview

MATIN is a local-first Windows application. The GUI, local API, and MCP stdio
server use the same `CoreEngine`; remote requests, when configured, are routed
back to that local engine rather than executing in a separate tool engine.

```text
MCP client
  ├─ stdio ───────────────> mcp_server ─┐
  ├─ loopback HTTP ───────> api ────────┼─> CoreEngine ─> SecurityManager / AuditStore
  └─ remote OAuth/MCP ────> Relay <─WSS─┘
                                  Local Agent

PySide6 GUI ─> ServerController ─> loopback API server + Local Agent
```

## Project boundaries

- `src/matin_commander/core/`: tool implementations, invocation, structured
  results, and the 35-tool catalogue.
- `src/matin_commander/security/`: local allowed-root validation, symlink
  checks, and confirmation policy.
- `src/matin_commander/storage/`: local SQLite audit persistence.
- `src/matin_commander/api/`: loopback REST and local Streamable HTTP adapter.
- `src/matin_commander/mcp_server.py`: local MCP stdio adapter.
- `src/matin_commander/gui/` and `app.py`: PySide6 presentation, lifecycle,
  local server controller, and remote pairing controls.
- `src/matin_commander/remote/`: paired Local Agent, Relay URL validation, and
  device credential access via the Windows credential store.
- `src/matin_commander/relay/`: separate self-hostable ASGI Relay, owner/device
  state, OAuth flows, WebSocket broker, and remote MCP adapter.

## Local tool flow

The MCP transports convert requests to CoreEngine invocations. The engine
records redacted operation metadata in SQLite and returns structured results.
File tools validate paths against configured allowed roots, reject
symlinks/junctions and UNC paths, and require a fresh GUI confirmation for
every mutation. Subprocess output is captured within a fixed bound. Arbitrary
command and test tools are retained in the catalogue but disabled until
operating-system-level isolation is implemented.

The desktop REST API binds to `127.0.0.1`. `/health` is unauthenticated; other
documented local REST and Streamable HTTP routes require the local Bearer
token. The local stdio server is a child process trusted by its launching MCP
client. It has no GUI confirmation callback, so file mutations fail closed.

## Optional remote flow

1. The operator runs a separate Relay and provisions its account, database,
   public URL, and TLS/WSS termination when needed.
2. The desktop user enters a Relay URL and one-time pairing code. The app
   stores a distinct device credential through the Windows credential store;
   the local REST API token is not forwarded.
3. The Local Agent initiates an outbound WebSocket connection. The app does
   not require an inbound Windows port.
4. An MCP client uses the Relay's OAuth and remote MCP endpoints. The Relay
   checks account/device ownership and routes requests to the paired agent.
5. The agent applies its local remote-tool policy and dispatches eligible
   calls through the same CoreEngine and local path policy.

Remote file changes are independently disabled by default and still require
local GUI confirmation. Arbitrary terminal execution remains disabled even
when the remote terminal option is enabled. Remote process termination and
overwrites are not offered. See
[SECURITY.md](SECURITY.md) for limitations and
[AI_INTEGRATION.md](AI_INTEGRATION.md) for configuration guidance.

## Deployment boundary

MATIN does not provide a hosted Relay. A public deployment requires the
operator to secure accounts, database, backups, certificates, allowed origins,
monitoring, and updates. Plain HTTP is only permitted for loopback development.
No particular third-party MCP client or ChatGPT product surface is guaranteed
by the architecture.
