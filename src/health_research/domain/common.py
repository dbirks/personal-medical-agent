"""Shared typed submodels used across services (spec §5.3, §7.2)."""

from __future__ import annotations

from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=False)


class TimePrecision(StrEnum):
    YEAR = "year"
    MONTH = "month"
    DAY = "day"
    MINUTE = "minute"
    SECOND = "second"
    UNKNOWN = "unknown"


class TimeRange(Strict):
    """A possibly imprecise time span. Original text is retained; never invent a day for a month-only date."""

    start: str | None = None  # ISO-8601 prefix matching precision, e.g. "2021-03"
    end: str | None = None
    precision: TimePrecision = TimePrecision.UNKNOWN
    original: str | None = None


class CodeRef(Strict):
    system: str | None = None
    code: str
    display: str | None = None
    version: str | None = None


LocatorFormat = Literal["json_pointer", "text_span", "xml_element", "pdf_page_span", "user_message", "analysis_output"]
AccessLevel = Literal["metadata_only", "abstract", "full_text", "record", "derived"]


class Locator(Strict):
    format: LocatorFormat
    json_pointer: str | None = None  # RFC 6901, for FHIR JSON / analysis outputs
    section: str | None = None
    start: int | None = Field(default=None, ge=0)  # character offsets in the artifact text
    end: int | None = Field(default=None, ge=0)
    page: int | None = Field(default=None, ge=0)
    element_id: str | None = None


class CitationRef(Strict):
    """A citation handle issued by the backend when a tool actually read a passage (§5.3)."""

    handle: str | None = None  # issued by citation registry; preferred
    source_version_id: str
    artifact_hash: str
    locator: Locator
    excerpt: str = Field(max_length=2000)
    retrieved_by_execution_id: str | None = None
    access_level: AccessLevel | None = None


class Page[T](BaseModel):
    items: list[T]
    next_cursor: str | None = None
    limitations: list[str] = Field(default_factory=list)
