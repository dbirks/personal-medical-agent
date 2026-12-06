"""Resolve miscopied identifier handles to a unique near-miss among known ids.

Small local models routinely drop or swap a character when copying a 26-character ULID handle. Only ids that
were actually issued to the running investigation are candidates, so a *unique* near miss is safe to accept;
anything ambiguous or farther away is rejected exactly as before.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence

_MAX_LENGTH_DELTA = 4
_STRIP_CHARS = " \t\r\n\v\f\"'`\u201c\u201d\u2018\u2019"


def normalize_handle(candidate: str) -> str:
    """Strip surrounding whitespace/quotes/backticks and any trailing ``:`` or ``,``."""
    text = candidate.strip(_STRIP_CHARS)
    while text and text[-1] in ":,":
        text = text[:-1].strip(_STRIP_CHARS)
    return text


def _prefix(identifier: str) -> str | None:
    head, sep, _ = identifier.partition("_")
    return head if sep else None


def _levenshtein(a: str, b: str) -> int:
    if len(a) > len(b):
        a, b = b, a
    previous = list(range(len(a) + 1))
    for j in range(1, len(b) + 1):
        current = [j] + [0] * len(a)
        char_b = b[j - 1]
        for i in range(1, len(a) + 1):
            cost = 0 if a[i - 1] == char_b else 1
            current[i] = min(previous[i] + 1, current[i - 1] + 1, previous[i - 1] + cost)
        previous = current
    return previous[len(a)]


def resolve_near_miss(candidate: str, known: Iterable[str], max_distance: int = 4) -> str | None:
    """Return the single closest known id for a miscopied ``candidate``, or ``None``.

    Requires an unambiguous best match within ``max_distance`` edits, the same ``<prefix>_`` as the candidate,
    and a length within 4 characters of it.
    """
    text = normalize_handle(candidate)
    if not text:
        return None
    known_ids = [k for k in known if k]
    if text in known_ids:
        return text
    prefix = _prefix(text)
    if prefix is None or max_distance < 1:
        return None
    length_limit = min(max_distance, _MAX_LENGTH_DELTA)
    distances: list[tuple[int, str]] = []
    for candidate_id in known_ids:
        if _prefix(candidate_id) != prefix:
            continue
        if abs(len(candidate_id) - len(text)) > length_limit:
            continue
        distance = _levenshtein(text, candidate_id)
        if distance <= max_distance:
            distances.append((distance, candidate_id))
    if not distances:
        return None
    best_distance = min(distance for distance, _ in distances)
    best = [candidate_id for distance, candidate_id in distances if distance == best_distance]
    return best[0] if len(best) == 1 else None


def repair_ids(
    ids: Sequence[str],
    known: Iterable[str],
    max_distance: int = 4,
) -> tuple[list[str], list[str]]:
    """Rewrite ``ids`` through :func:`resolve_near_miss`.

    Returns ``(fixed, unresolved)`` where ``fixed`` preserves order and leaves unrecoverable entries untouched,
    and ``unresolved`` lists the original ids that neither matched nor repaired.
    """
    known_ids = list(known)
    fixed: list[str] = []
    unresolved: list[str] = []
    for identifier in ids:
        if identifier in known_ids:
            fixed.append(identifier)
            continue
        resolved = resolve_near_miss(identifier, known_ids, max_distance)
        if resolved is None:
            fixed.append(identifier)
            unresolved.append(identifier)
        else:
            fixed.append(resolved)
    return fixed, unresolved
