"""Offline "find your health system" index built by scripts/build_fhir_directory.py.

Public data only (brand names + published FHIR base URLs); no network access at runtime.
"""

from __future__ import annotations

import gzip
import json
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field

from health_research.config import Settings

# Built from Epic's ~98 MB Brands bundle by scripts/build_fhir_directory.py; gzipped (~95k entries).
REPO_FIXTURE = Path(__file__).resolve().parents[4] / "fixtures" / "directory" / "epic-brands.json.gz"

# path -> (mtime_ns, directory); reparsed only when the file changes
_CACHE: dict[str, tuple[int, Directory]] = {}


class DirectoryItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str
    aliases: list[str] = Field(default_factory=list)
    city: str = ""
    state: str = ""
    fhir_base_url: str


class _DirectoryFile(BaseModel):
    """On-disk artifact; tolerant of extra keys added by future builder versions."""

    model_config = ConfigDict(extra="ignore")

    source: str | None = None
    generated_at: str | None = None
    vendor: str | None = None
    items: list[DirectoryItem] = Field(default_factory=list)


class Directory:
    def __init__(
        self,
        items: list[DirectoryItem] | None = None,
        *,
        generated_at: str | None = None,
        source: str | None = None,
        vendor: str | None = None,
    ) -> None:
        self.items = items or []
        self.generated_at = generated_at
        self.source = source
        self.vendor = vendor

    def __len__(self) -> int:
        return len(self.items)

    def search(self, q: str, limit: int = 20) -> list[DirectoryItem]:
        """Case-insensitive AND match over name+aliases+city+state; name-prefix matches first, then by name."""
        tokens = q.lower().split()
        if not tokens or limit <= 0:
            return []
        matches: list[tuple[int, str, int, DirectoryItem]] = []
        for index, item in enumerate(self.items):
            haystack = " ".join([item.name, *item.aliases, item.city, item.state]).casefold()
            if not all(token in haystack for token in tokens):
                continue
            name = item.name.casefold()
            tier = 0 if any(name.startswith(token) for token in tokens) else 1
            matches.append((tier, name, index, item))
        matches.sort(key=lambda row: (row[0], row[1], row[2]))
        return [row[3] for row in matches[:limit]]


def directory_path(settings: Settings) -> Path:
    """Override copy under data_dir wins over the fixture shipped in the repo."""
    return settings.data_dir / "directory" / "epic-brands.json"


def _read(path: Path) -> _DirectoryFile:
    raw = path.read_bytes()
    if path.suffix == ".gz":
        raw = gzip.decompress(raw)
    data = json.loads(raw)
    # Trusted build artifact with tens of thousands of rows: construct without per-row validation.
    items = [
        DirectoryItem.model_construct(
            name=str(row["name"]),
            aliases=list(row.get("aliases") or []),
            city=str(row.get("city") or ""),
            state=str(row.get("state") or ""),
            fhir_base_url=str(row["fhir_base_url"]),
        )
        for row in data.get("items") or []
    ]
    return _DirectoryFile.model_construct(
        source=data.get("source"),
        generated_at=data.get("generated_at"),
        vendor=data.get("vendor"),
        items=items,
    )


def load_directory(settings: Settings) -> Directory:
    override = directory_path(settings)
    for path in (override, override.with_name(override.name + ".gz"), REPO_FIXTURE):
        try:
            stat = path.stat()
        except OSError:
            continue
        if not stat.st_size:
            continue
        cached = _CACHE.get(str(path))
        if cached is not None and cached[0] == stat.st_mtime_ns:
            return cached[1]
        try:
            parsed = _read(path)
        except (
            OSError,
            ValueError,
            KeyError,
            TypeError,
            AttributeError,
        ):  # unreadable or malformed artifact -> fall through
            continue
        directory = Directory(
            parsed.items,
            generated_at=parsed.generated_at,
            source=parsed.source,
            vendor=parsed.vendor,
        )
        _CACHE[str(path)] = (stat.st_mtime_ns, directory)
        return directory
    return Directory()


def clear_cache() -> None:
    _CACHE.clear()
