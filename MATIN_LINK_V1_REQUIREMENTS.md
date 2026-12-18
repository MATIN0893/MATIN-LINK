# MATIN LINK V1 — Product Requirements

**Status:** requirements baseline only. This document does not claim that the
MATIN LINK product, mobile client, new installer, or refreshed interface has
been implemented.

## 1. Product goal

MATIN LINK V1 will provide a provider-neutral, user-controlled bridge between
AI clients and explicitly authorized local computer tools. The existing MATIN
Core remains responsible for tool execution, security decisions, audit, and
local persistence; transports and clients must not bypass those controls.

## 2. Client and transport requirements

- Support compatible AI clients through MCP and an authenticated REST API.
- Preserve the current MCP tool names, Streamable HTTP transport, endpoint,
  Bearer authentication, and existing REST contracts unless a documented,
  tested compatibility change is approved.
- Provide a tested local MCP configuration for Codex Desktop. Local stdio
  remains the preferred option when the client supports it.
- Provide a tested ChatGPT Desktop connection using a supported MCP or REST
  path and the client's secure credential mechanism.
- Support ChatGPT Web through an explicitly configured protected remote
  channel. Use TLS/WSS, short-lived or revocable credentials, OAuth
  Authorization Code with PKCE where the client requires OAuth, and verified
  account/device ownership. Do not expose the desktop listener to the public
  Internet or rely on undocumented plan features.
- Provide phone access through an authenticated, mobile-friendly remote
  interface backed by the protected Relay channel. Pairing, device revocation,
  account logout, confirmation, and audit must be available without exposing
  arbitrary desktop commands.
- Keep provider-specific AI APIs and cloud API keys outside MATIN Core.

## 3. Security and execution requirements

- Keep arbitrary command, script, and test execution disabled until an
  independently verified OS-level isolation design is available. GUI approval,
  a different working directory, command-string filtering, timeouts, and
  output caps do not count as isolation.
- Fail closed if a required GUI confirmation is unavailable, times out, or is
  rejected. Show the operation, relevant paths/command, and working directory
  before approval; confirmations must be single-use.
- Apply allowed-root validation to every local and remote file operation.
  Reject path traversal, UNC paths, alternate data streams, reparse points,
  and unsafe links. Any remaining race limitation must be stated.
- Bound HTTP and WebSocket input, execution time, output, concurrency, and
  subprocess lifetime. Add deployment-level throttling for Internet-facing
  services.
- Store credentials using Windows-protected storage or an equivalent OS
  credential vault. Never write plaintext secrets to audit logs, source,
  shared client configuration, or release artifacts.
- Audit allowed and denied operations with timestamp, actor/transport where
  available, action, result, duration, exit status, and confirmation outcome.
  Do not record bearer credentials, passwords, command bodies, or file content.

## 4. Installation and release requirements

- Provide a PowerShell per-user installer that checks prerequisites and package
  hashes, makes no unapproved system-wide changes, and never changes the
  machine's PowerShell Execution Policy.
- Provide a self-contained Windows EXE installer suitable for clean Windows
  10/11 x64 machines. Test install, upgrade, repair, and uninstall; preserve
  user settings and audit data unless the user explicitly chooses removal.
- Publish source and signed release artifacts through a public GitHub
  repository only after reviewing the complete published history and tree for
  personal paths, local data, and secrets. Never publish the private baseline
  history or overwrite an unrelated repository.
- Publish installation, architecture, security, changelog, and release notes.
  Provide checksums and signing information for each release artifact.

## 5. Interface and monitoring requirements

- Use a predominantly black/dark interface with an electric-blue accent.
- Maintain readable contrast, keyboard navigation, visible focus, and clear
  status/error states; color alone must not communicate state.
- Provide a live dashboard for CPU, RAM, disk capacity, network activity, and
  local server/Relay status. Show refresh time and unavailable/permission-
  denied states rather than inventing measurements.
- Treat the UI as presentation only. Authorization, confirmation, and policy
  enforcement remain in the security/core layers.

## 6. Compatibility and acceptance gates

- Keep Python 3.12, FastAPI, the current Streamable HTTP MCP endpoint, Bearer
  authentication, GUI startup behavior, and all 35 existing MCP tool names
  during the transition.
- Verify MCP `initialize`, `tools/list`, and `tools/call` for
  `computer_status`, `list_files`, and `read_file`; verify REST authentication,
  body limits, and unchanged response shapes.
- Verify GUI approval, no-GUI denial, path escape denial, Relay login
  throttling, input-size rejection, token protection, and secret-free audit
  events on Windows.
- Test Codex Desktop, ChatGPT Desktop, ChatGPT Web, and phone workflows against
  supported client versions before describing them as compatible.
- Do not begin a full product rename or GUI rewrite as part of this requirements
  baseline.
