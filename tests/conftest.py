from pathlib import Path

import pytest

from software_factory.config import FactoryConfig
from software_factory.storage import Storage
from software_factory.workflow import Factory


@pytest.fixture
def factory(tmp_path: Path) -> Factory:
    config = FactoryConfig(state_dir=tmp_path / "state", clarification_timeout_seconds=60)
    return Factory(Storage(config.database_path), config=config)
