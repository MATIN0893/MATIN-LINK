# Testing

Run:

```powershell
python -m pytest -q --basetemp=build\pytest
```

Tests use temporary directories and isolated SQLite databases. Suites cover
core operations, REST and MCP transports, path traversal, sensitive filenames,
mutation confirmation, process/computer introspection,
audit migration, bounded subprocess capture and timeouts, HTTP/stdio/WebSocket
input limits, DPAPI token migration, and expired OAuth refresh tokens.

Remote tests cover one-time pairing, owner isolation, PKCE login/approval/token
exchange, Streamable HTTP, WSS command routing, reconnect after a relay restart,
TLS-only non-loopback URLs, and default-deny remote command/write policies.

The tests prove that arbitrary execution is disabled; they do not prove an
execution sandbox exists. Symlink and hard-link tests may be skipped when the
Windows environment does not grant the required filesystem privileges.

Latest full run: **95 passed, 3 skipped, 1 warning**. The skips cover two
security tests and one launcher test that could not create symlinks or
hardlinks under the current Windows permissions. The warning is Starlette's
deprecation notice for its `httpx`-based `TestClient`.

Packaging checks validate the existing portable package. Rebuild the portable
executable from the reviewed source before publishing; the preserved baseline
package is not the hardened build. Inno Setup compilation requires its
Windows-only compiler.
