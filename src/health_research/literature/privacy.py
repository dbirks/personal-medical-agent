from __future__ import annotations

import re
from collections.abc import Iterable

from health_research.domain.common import Strict


class QueryDecision(Strict):
    allowed: bool
    sanitized: str
    reasons: list[str]


def check_outbound_query(query: str, *, known_identifiers: Iterable[str] = ()) -> QueryDecision:
    """Screen common identifiers; this heuristic does not guarantee anonymity."""
    reasons = []
    if len(query) > 300:
        reasons.append("contains a raw-text dump")
    for identifier in known_identifiers:
        if identifier and re.search(r"(?<!\w)" + re.escape(identifier) + r"(?!\w)", query, re.IGNORECASE):
            reasons.append("contains a known identifier")
            break
    patterns = [
        (r"\b[\w.+-]+@[\w.-]+\.[a-z]{2,}\b", "contains an email address"),
        (
            r"(?<!\d)(?:\+?1[\s.-]?)?(?:\(\d{3}\)|\d{3})[\s.-]\d{3}[\s.-]\d{4}(?!\d)",
            "contains a phone number",
        ),
        (r"\b\d{3}-\d{2}-\d{4}\b", "contains an SSN-like number"),
        (
            r"\b\d+\s+(?:[\w.]+\s+){1,5}(?:street|st|avenue|ave|road|rd|lane|ln|drive|dr|boulevard|blvd)\b",
            "contains a street address",
        ),
    ]
    for pattern, reason in patterns:
        if re.search(pattern, query, re.IGNORECASE):
            reasons.append(reason)
    sanitized = re.sub(r"\b(\d{4})-\d{2}-\d{2}\b", r"\1", query)
    sanitized = re.sub(r"\b\d{2}/\d{2}/(\d{4})\b", r"\1", sanitized)
    for match in re.finditer(r"\d{6,}", sanitized):
        prefix = sanitized[max(0, match.start() - 50) : match.start()]
        if not re.search(
            r"(?:NCT|PMID|PMC)\s*:?\s*$|(?:doi\s*:?\s*|10\.\d{4,9}/\S*)$", prefix, re.IGNORECASE
        ):
            reasons.append("contains a long identifying number")
            break
    return QueryDecision(allowed=not reasons, sanitized=sanitized, reasons=reasons)
