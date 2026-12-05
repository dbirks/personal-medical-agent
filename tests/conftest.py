from __future__ import annotations

from pathlib import Path

import pytest

from health_research.config import Settings
from health_research.operational.db import Database


@pytest.fixture
def tmp_settings(tmp_path: Path) -> Settings:
    return Settings(data_dir=tmp_path / "data", model_mode="fake")


@pytest.fixture
def db(tmp_path: Path) -> Database:
    d = Database(tmp_path / "op.sqlite")
    d.migrate()
    yield d
    d.close()
