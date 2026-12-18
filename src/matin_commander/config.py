from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
import os
import secrets


@dataclass
class Settings:
    allowed_roots: list[Path] = field(default_factory=lambda: [Path.cwd()])
    server_host: str = "127.0.0.1"
    server_port: int = 8765
    api_token: str = field(default_factory=lambda: secrets.token_urlsafe(32))
    mcp_allowed_origins: list[str] = field(default_factory=lambda: [
        origin.strip()
        for origin in os.getenv("MATIN_MCP_ALLOWED_ORIGINS", "").split(",")
        if origin.strip()
    ])
    command_timeout_seconds: int = 30
    max_output_chars: int = 100_000
    max_file_size_bytes: int = 20 * 1024 * 1024
    allow_delete: bool = False
    allow_process_terminate: bool = False
    start_with_windows: bool = False
    data_dir: Path = field(default_factory=lambda: Path(os.getenv(
        "LOCALAPPDATA", str(Path.cwd()))) / "MATIN DESKTOP COMMANDER")

    @property
    def database_path(self) -> Path:
        return self.data_dir / "matin.db"
