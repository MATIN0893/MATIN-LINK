from pathlib import Path

import pytest

from matin_commander.config import Settings
from matin_commander.core.engine import CoreEngine
from matin_commander.security.manager import SecurityManager
from matin_commander.storage.audit import AuditStore


@pytest.fixture
def engine(tmp_path: Path) -> CoreEngine:
    settings = Settings(
        allowed_roots=[tmp_path],
        data_dir=tmp_path / "data",
        api_token="test-token",
        allow_delete=False,
        allow_process_terminate=False,
    )
    settings.data_dir.mkdir(parents=True)
    security = SecurityManager(
        [tmp_path],
        confirmation=lambda _operation: True,
        allow_delete=False,
        allow_process_terminate=False,
    )
    audit = AuditStore(settings.database_path)
    return CoreEngine(settings, security, audit)
