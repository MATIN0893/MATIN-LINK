# Remote Architecture Implementation Plan

## Phase 1 - Preserve the local agent
- Keep the existing 35 `CoreEngine` tools and local REST routes unchanged.
- Keep stdio MCP working and add spec-shaped Streamable HTTP without replacing
  the legacy local `/mcp` route.
- Add an outbound-only Local Agent using a separate device credential.
- Implement heartbeat, reconnection, and local remote-command policy.

## Phase 2 - MATIN Relay
- Add a separate `matin-relay` ASGI entry point and SQLite store.
- Implement account isolation, device pairing/registration/revocation, online
  status, and active-session tracking.
- Keep credentials hashed at rest and avoid transmitting the local API token.

## Phase 3 - Remote MCP and OAuth
- Add dynamic OAuth client registration.
- Implement browser Authorization Code + PKCE, token exchange, refresh, and
  revocation.
- Add owner-scoped Streamable HTTP tools/list and tools/call routing.
- Test unauthorized, cross-owner, offline-device, PKCE, and routing cases.

## Phase 4 - Desktop UI
- Add relay URL/pairing controls, device ID, connection state, clients/sessions,
  disconnect, and explicit remote terminal policy.

## Phase 5 - Verification and integration guidance
- Run all unit, integration, and security tests.
- Document local/self-hosted launch, Ollama/local MCP, remote client setup,
  HTTPS requirements, and ChatGPT publication caveats.
- No publication or Git push.

## Status
Architecture and implementation plan recorded. Implementation and verification
are in progress; remote hosting/public connector availability is not asserted.
