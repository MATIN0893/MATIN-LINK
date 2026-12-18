from __future__ import annotations

import os
from pathlib import Path

import uvicorn

from matin_commander.relay.app import create_relay_app
from matin_commander.relay.broker import MAX_AGENT_MESSAGE_BYTES
from matin_commander.relay.store import RelayStore


def main() -> None:
    data_path = Path(os.environ.get(
        "MATIN_RELAY_DATABASE", str(Path.cwd() / "relay-data" / "matin-relay.sqlite3")
    ))
    public_url = os.environ.get("MATIN_RELAY_PUBLIC_URL", "http://127.0.0.1:8787")
    origins = {
        origin.strip()
        for origin in os.environ.get("MATIN_RELAY_ALLOWED_ORIGINS", "").split(",")
        if origin.strip()
    }
    app = create_relay_app(
        RelayStore(data_path),
        public_url=public_url,
        allowed_origins=origins,
    )
    uvicorn.run(
        app, host="127.0.0.1",
        port=int(os.environ.get("MATIN_RELAY_PORT", "8787")),
        log_level="info", log_config=None,
        ws_max_size=MAX_AGENT_MESSAGE_BYTES,
        limit_concurrency=100,
        proxy_headers=False,
    )


if __name__ == "__main__":
    main()
