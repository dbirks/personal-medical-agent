"""Process-wide service container. The orchestrator owns this file; workers expose constructors and the
orchestrator wires them here after review."""

from __future__ import annotations

import fcntl
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from health_research.config import Settings
from health_research.operational.db import Database


class DataDirLocked(RuntimeError):
    pass


@dataclass
class Services:
    settings: Settings
    db: Database
    extras: dict[str, Any] = field(default_factory=dict)
    _lock_fd: int | None = None

    def close(self) -> None:
        for svc in reversed(list(self.extras.values())):
            close = getattr(svc, "close", None)
            if callable(close):
                close()
        self.db.close()
        if self._lock_fd is not None:
            os.close(self._lock_fd)
            self._lock_fd = None


def acquire_data_dir(data_dir: Path) -> int:
    """Exclusive ownership of the data directory: one owning process (spec §3.2, §18.2)."""
    data_dir.mkdir(parents=True, exist_ok=True)
    fd = os.open(data_dir / ".owner.lock", os.O_RDWR | os.O_CREAT, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError as e:
        os.close(fd)
        raise DataDirLocked(f"data directory {data_dir} is owned by another process") from e
    os.ftruncate(fd, 0)
    os.write(fd, str(os.getpid()).encode())
    return fd


def build_services(settings: Settings, *, lock: bool = True) -> Services:
    lock_fd = acquire_data_dir(settings.data_dir) if lock else None
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    db = Database(settings.sqlite_path)
    db.migrate()
    services = Services(settings=settings, db=db, _lock_fd=lock_fd)
    _wire(services)
    return services


def _wire(services: Services) -> None:
    """Construct long-lived services. Order matters: dependencies first."""
    from health_research.knowledge.graph_db import GraphDB
    from health_research.operational.events import EventBus

    services.extras["events"] = EventBus(services.db)
    graph = GraphDB(services.settings.graph_path)
    graph.migrate()
    services.extras["graph"] = graph
    services.extras["broker"] = _build_broker(services)


def _build_broker(services: Services):
    """The single inference broker (spec §10.2). Live mode never falls back to anything else."""
    from health_research.inference.broker import InferenceBroker
    from health_research.inference.fake import FakeTransport
    from health_research.inference.openai_compat import OpenAICompatTransport

    s = services.settings
    if s.model_mode == "live":
        if not s.model_base_url:
            raise RuntimeError("MODEL_MODE=live requires MODEL_BASE_URL")
        key = s.model_api_key.get_secret_value() if s.model_api_key else None
        transport = OpenAICompatTransport(s.model_base_url, s.model_name, api_key=key, timeout_s=s.model_timeout_s)
    else:
        transport = FakeTransport()
    broker = InferenceBroker(services.db, transport, s.inference_concurrency, timeout_s=s.model_timeout_s)
    broker.recover_on_startup()
    return broker
