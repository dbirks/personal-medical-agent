from __future__ import annotations

import json

import pytest

from health_research.domain.common import Locator
from health_research.evidence.passages import LocatorError, find_passages, resolve_locator, text_of


def test_find_passages_case_insensitive():
    text = "A fictional note contains a MEANINGFUL passage."
    spans = find_passages(text, "meaningful", window=20)
    assert len(spans) == 1 and "MEANINGFUL" in text[slice(*spans[0])]
    assert find_passages(text, "absent") == []


def test_find_passages_window_bound():
    text = "alpha bravo charlie delta echo foxtrot golf"
    start, end = find_passages(text, "charlie", window=20)[0]
    assert end - start <= 20
    assert "charlie" in text[start:end]
    assert start == 0 or text[start - 1].isspace()
    assert end == len(text) or text[end].isspace()


def test_find_passages_max_hits():
    assert len(find_passages("one one one one", "one", window=3, max_hits=2)) == 2
    assert find_passages("one", "one", max_hits=0) == []


def test_find_passages_preserves_matching_word():
    text = "before extraordinary after"
    start, end = find_passages(text, "ordinary", window=5)[0]
    assert text[start:end] == "extraordinary"


@pytest.mark.parametrize("media", ["application/json", "application/fhir+json"])
def test_text_of_json(media):
    assert text_of('{"z":1,"a":"é"}'.encode(), media) == json.dumps(
        {"z": 1, "a": "é"}, indent=2, sort_keys=True, ensure_ascii=False
    )


def test_text_of_html():
    assert text_of(b"<p>Hi</p><script>danger()</script>", "text/html") == "Hidanger()"


def test_text_of_xml():
    assert text_of(b"<root>Hello <b>fiction</b>.</root>", "application/xml") == "Hello fiction."


def test_json_pointer_escaping_and_array():
    data = b'{"a/b":["fiction",{"~":3}]}'
    assert (
        resolve_locator(data, "application/json", Locator(format="json_pointer", json_pointer="/a~1b/1/~0"))
        == "3"
    )


@pytest.mark.parametrize("pointer", ["/a/01", "/a/9", "/missing", "/a/~2"])
def test_bad_pointer(pointer):
    with pytest.raises(LocatorError):
        resolve_locator(
            b'{"a":[1]}', "application/json", Locator(format="json_pointer", json_pointer=pointer)
        )


def test_out_of_bounds_span():
    with pytest.raises(LocatorError):
        resolve_locator(b"short", "text/plain", Locator(format="text_span", start=0, end=6))


def test_xml_element():
    xml = b'<root><p id="x">Hello <b>fiction</b>.</p></root>'
    assert (
        resolve_locator(xml, "application/xml", Locator(format="xml_element", element_id="x"))
        == "Hello fiction."
    )


def test_find_passages_merges_overlapping_windows() -> None:
    text = '"display": "Fictional glucose panel", "text": "Fictional glucose panel (synthetic fixture)"'
    spans = find_passages(text, "Fictional glucose panel", window=80)
    assert len(spans) == 1
