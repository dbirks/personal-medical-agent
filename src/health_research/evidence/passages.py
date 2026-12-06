"""Resolve passages against immutable evidence artifacts."""

from __future__ import annotations

import json
import re
from html.parser import HTMLParser
from xml.etree import ElementTree

from health_research.domain.common import Locator


class LocatorError(ValueError):
    """A locator cannot be resolved against the artifact."""


class _TextExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []

    def handle_data(self, data: str) -> None:
        self.parts.append(data)


def text_of(artifact_bytes: bytes, media_type: str) -> str:
    text = artifact_bytes.decode("utf-8")
    media_type = media_type.split(";", 1)[0].strip().lower()
    if media_type in ("application/json", "application/fhir+json"):
        return json.dumps(json.loads(text), indent=2, sort_keys=True, ensure_ascii=False)
    if media_type in (
        "text/html",
        "application/xhtml+xml",
        "application/xml",
        "text/xml",
    ) or media_type.endswith("+xml"):
        parser = _TextExtractor()
        parser.feed(text)
        parser.close()
        return "".join(parser.parts)
    if media_type.startswith("text/"):
        return text
    raise ValueError(f"unsupported media type: {media_type}")


def resolve_locator(artifact_bytes: bytes, media_type: str, locator: Locator) -> str:
    try:
        if locator.format == "json_pointer":
            pointer = locator.json_pointer
            if pointer is None or (pointer and not pointer.startswith("/")):
                raise LocatorError("invalid JSON pointer")
            value = json.loads(artifact_bytes.decode("utf-8"))
            for token in pointer.split("/")[1:]:
                if re.search(r"~(?![01])", token):
                    raise LocatorError("invalid JSON pointer escape")
                token = token.replace("~1", "/").replace("~0", "~")
                if isinstance(value, list):
                    if not re.fullmatch(r"0|[1-9][0-9]*", token):
                        raise LocatorError("invalid array index")
                    value = value[int(token)]
                elif isinstance(value, dict):
                    value = value[token]
                else:
                    raise LocatorError("pointer traverses scalar")
            return value if isinstance(value, str) else json.dumps(value, sort_keys=True)
        if locator.format == "text_span":
            text = text_of(artifact_bytes, media_type)
            if (
                locator.start is None
                or locator.end is None
                or not 0 <= locator.start < locator.end <= len(text)
            ):
                raise LocatorError("text span out of bounds")
            return text[locator.start : locator.end]
        if locator.format == "xml_element":
            if not locator.element_id:
                raise LocatorError("missing element id")
            root = ElementTree.fromstring(artifact_bytes)
            for element in root.iter():
                if element.get("id") == locator.element_id:
                    return "".join(element.itertext())
            raise LocatorError("element not found")
        raise LocatorError(f"unsupported locator format: {locator.format}")
    except (KeyError, IndexError, UnicodeError, json.JSONDecodeError, ElementTree.ParseError) as exc:
        raise LocatorError("locator could not be resolved") from exc


def find_passages(text: str, query: str, *, window: int = 300, max_hits: int = 5) -> list[tuple[int, int]]:
    if not query or window < 1 or max_hits < 1:
        return []
    spans: list[tuple[int, int]] = []
    for match in re.finditer(re.escape(query), text, re.IGNORECASE):
        word_start, word_end = match.start(), match.end()
        while word_start > 0 and not text[word_start - 1].isspace():
            word_start -= 1
        while word_end < len(text) and not text[word_end].isspace():
            word_end += 1
        start = max(0, match.start() - max(0, window - len(match.group())) // 2)
        end = min(len(text), max(match.end(), start + window))
        start, end = min(start, word_start), max(end, word_end)
        while start < word_start and start > 0 and not text[start - 1].isspace():
            start += 1
        while end > word_end and end < len(text) and not text[end].isspace():
            end -= 1
        while end - start > window and start < word_start:
            start += 1
            while start < word_start and not text[start - 1].isspace():
                start += 1
        while end - start > window and end > word_end:
            end -= 1
            while end > word_end and not text[end].isspace():
                end -= 1
        if spans and start <= spans[-1][1]:
            # Overlapping windows would render the shared text twice: merge them.
            spans[-1] = (spans[-1][0], max(spans[-1][1], end))
            continue
        spans.append((start, end))
        if len(spans) >= max_hits:
            break
    return spans
