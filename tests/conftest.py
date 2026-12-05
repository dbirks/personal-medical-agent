from __future__ import annotations

# --- RSS watchdog -----------------------------------------------------------------------------------------
# The dev box is memory-constrained and shared by several agents. A runaway test once reached 12 GB and got
# the OOM killer to take down unrelated processes. Abort this pytest process early instead.
import os
import sys
import threading
import time
from pathlib import Path

import pytest

from health_research.config import Settings
from health_research.operational.db import Database

_RSS_LIMIT_MB = int(os.environ.get("PYTEST_RSS_LIMIT_MB", "3072"))


def _rss_mb() -> float:
    try:
        with open("/proc/self/status") as f:
            for line in f:
                if line.startswith("VmRSS:"):
                    return int(line.split()[1]) / 1024
    except OSError:
        pass
    return 0.0


def _watchdog() -> None:
    while True:
        time.sleep(0.5)
        if _rss_mb() > _RSS_LIMIT_MB:
            sys.stderr.write(f"\n[conftest] RSS exceeded {_RSS_LIMIT_MB} MB; aborting pytest (runaway test?)\n")
            sys.stderr.flush()
            os._exit(99)


if _RSS_LIMIT_MB > 0 and sys.platform.startswith("linux"):
    threading.Thread(target=_watchdog, name="rss-watchdog", daemon=True).start()


@pytest.fixture(autouse=True)
def _testclient_host(monkeypatch: pytest.MonkeyPatch) -> None:
    """Starlette's TestClient sends Host: testserver; allow it for tests only."""
    monkeypatch.setenv("ALLOWED_HOSTS", '["testserver"]')


@pytest.fixture
def tmp_settings(tmp_path: Path) -> Settings:
    return Settings(data_dir=tmp_path / "data", model_mode="fake", run_workers=False)


@pytest.fixture
def db(tmp_path: Path) -> Database:
    d = Database(tmp_path / "op.sqlite")
    d.migrate()
    yield d
    d.close()
