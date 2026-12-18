# MATIN LINK V1 — release preparation status

## Status: not ready to publish

- Changes are being prepared locally on `security-hardening-release`.
- The `baseline` branch and original baseline commit are preserved. No GitHub
  remote, repository publication, pull request, or release was created.
- The existing portable package was not rebuilt or changed; it predates the
  hardening work and must not be presented as the hardened build.
- Arbitrary command and test execution remains disabled. No Windows Sandbox,
  restricted-token, AppContainer, or Job Object isolation has been implemented
  or certified.
- Relay request, authentication, and concurrency controls have been added, but
  public deployment still requires trusted-edge controls and operational
  review.
- No new signed executable or installer was built for these source changes.

## Prepared source changes

- Preserved the 35-tool catalogue, Python 3.12, FastAPI, GUI, Bearer
  authentication, Streamable HTTP endpoint, and existing MCP transport
  contracts.
- File mutations require a fresh GUI confirmation and fail closed when no
  confirmation callback is available. Remote approval does not replace local
  confirmation.
- Local filesystem validation rejects traversal, UNC paths, alternate data
  streams, symlinks, junctions, and multiply-linked files. TOCTOU races remain
  possible because handle-relative atomic Windows file operations are not
  implemented.
- Audit entries capture operation metadata, working directory, result,
  duration, exit code, and confirmation outcome without recording command
  text, file contents, or bearer tokens.
- HTTP request bodies, MCP stdio lines, Relay WebSocket messages, subprocess
  timeouts, and subprocess output are bounded. The Relay applies in-process
  failed-authentication throttling and limits concurrent HTTP body requests.
- Local API tokens are protected using current-user Windows DPAPI, with
  migration from legacy plaintext settings. Tunnel CLI access can decrypt the
  local token without displaying it.
- `MATIN_LINK_V1_REQUIREMENTS.md` records future product requirements only;
  it does not claim that ChatGPT Web, mobile control, a new UI, or an installer
  has been delivered.

## Verification

Full suite: **95 passed, 3 skipped, 1 warning** in 28.08 seconds on Python
3.12. The skips are symlink/hard-link tests for which this Windows environment
denied link creation. The warning is Starlette's deprecation notice for its
`httpx`-based `TestClient`. Tests do not certify third-party client UX, public
Relay operations, or OS-level execution isolation.

## Preserved pre-hardening artifacts

The baseline source archive remains at
`baseline-backup\matin-commander-baseline.zip` (SHA-256):

```text
8AEFF86AFFCC7DDC2ACBAA55E820E80FABEBBD6F4C59822006E4052FF0B0ACB3
```

The existing portable package also remains unchanged. This checksum identifies
the pre-hardening distribution only; do not publish it as the hardened build:

```text
BB2B2E89B30AA579CCC5832F0BFB03E8384157E05F2576CC59244A5D61B545D5
```

## Remaining release gates

1. Keep arbitrary execution disabled unless genuine OS-level isolation is
   implemented and independently validated.
2. Verify reverse-proxy rate, request-size, connection, TLS/WSS, logging, and
   retention controls for the intended Relay deployment.
3. Build a fresh portable artifact and installer from reviewed source; verify
   manifests and signing status.
4. Review the final public diff for credentials, local data, and stale claims.
5. Test supported Codex and ChatGPT client versions end-to-end before claiming
   compatibility.
6. Confirm the destination repository and visibility before creating a
   remote, pull request, or public release.
