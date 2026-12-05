"""Build the offline "find your health system" directory from Epic's public Brands bundle.

Usage: uv run python scripts/build_fhir_directory.py <bundle.json|URL> -o fixtures/directory/epic-brands.json

The upstream bundle (https://open.epic.com/Endpoints/Brands, ~98 MB) is downloaded once on a dev
machine; the app never queries it at runtime. Output is public data only: brand/facility names and
their FHIR base URLs.
"""

from __future__ import annotations

import argparse
import gzip
import json
import sys
import tempfile
from pathlib import Path
from typing import Any

import httpx

SOURCE_URL = "https://open.epic.com/Endpoints/Brands"
VENDOR = "epic"


def _strip_slash(address: str) -> str:
    return address.rstrip("/")


def _ref_id(reference: str, resource_type: str) -> str | None:
    """Resolve `<Type>/<id>` or the bundle-local `urn:uuid:<id>` form Epic's published bundle uses."""
    for prefix in (f"{resource_type}/", "urn:uuid:"):
        if reference.startswith(prefix):
            return reference[len(prefix) :]
    return None


def _city_state(resource: dict[str, Any]) -> tuple[str, str]:
    for addr in resource.get("address") or []:
        return str(addr.get("city") or ""), str(addr.get("state") or "")
    return "", ""


def build_items(bundle: dict[str, Any]) -> list[dict[str, Any]]:
    """Brand organizations with an active endpoint, plus facilities whose name differs from their brand."""
    endpoints: dict[str, str] = {}
    orgs: dict[str, dict[str, Any]] = {}
    order: list[str] = []
    for entry in bundle.get("entry") or []:
        resource = entry.get("resource") or {}
        rtype = resource.get("resourceType")
        if rtype == "Endpoint":
            if resource.get("status") != "active":
                continue
            ident = str(resource.get("id") or "")
            address = str(resource.get("address") or "")
            if ident and address:
                endpoints[ident] = _strip_slash(address)
        elif rtype == "Organization":
            ident = str(resource.get("id") or "")
            if ident:
                orgs[ident] = resource
                order.append(ident)

    def brand_url(org: dict[str, Any]) -> str | None:
        for ref in org.get("endpoint") or []:
            ident = _ref_id(ref.get("reference") or "", "Endpoint")
            if ident is None:
                continue
            url = endpoints.get(ident)
            if url:
                return url
        return None

    items: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()

    def add(name: str, aliases: list[str], city: str, state: str, url: str) -> None:
        key = (name, url)
        if name and url and key not in seen:
            seen.add(key)
            items.append(
                {"name": name, "aliases": aliases, "city": city, "state": state, "fhir_base_url": url}
            )

    for ident in order:
        org = orgs[ident]
        url = brand_url(org)
        if url is None:
            continue  # brand without an active published endpoint
        name = str(org.get("name") or "")
        city, state = _city_state(org)
        add(name, [str(a) for a in org.get("alias") or []], city, state, url)
        org["_url"] = url

    for ident in order:
        org = orgs[ident]
        brand_id = _ref_id((org.get("partOf") or {}).get("reference") or "", "Organization")
        if brand_id is None:
            continue
        brand = orgs.get(brand_id)
        url = (brand or {}).get("_url") or brand_url(brand or {})
        if not url:
            continue
        name = str(org.get("name") or "")
        if not name or name == str((brand or {}).get("name") or ""):
            continue
        city, state = _city_state(org)
        add(name, [str(a) for a in org.get("alias") or []], city, state, url)

    items.sort(key=lambda item: item["name"].casefold())
    return items


def _download(url: str, dest: Path) -> None:
    with httpx.Client(timeout=600.0, follow_redirects=True) as client, client.stream("GET", url) as response:
        response.raise_for_status()
        with dest.open("wb") as fh:
            fh.writelines(response.iter_bytes())


def _load_bundle(source: str) -> dict[str, Any]:
    if source.startswith(("http://", "https://")):
        print(f"downloading {source} ...", file=sys.stderr)
        with tempfile.TemporaryDirectory(prefix="fhir-brands-") as tmp:
            path = Path(tmp) / "bundle.json"
            _download(source, path)
            return json.loads(path.read_text(encoding="utf-8"))
    return json.loads(Path(source).read_text(encoding="utf-8"))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", help="path to the Brands bundle JSON, or its URL")
    parser.add_argument("-o", "--output", required=True, help="output path (.json, or .json.gz to gzip)")
    parser.add_argument("--vendor", default=VENDOR)
    parser.add_argument("--source-url", default=SOURCE_URL)
    args = parser.parse_args(argv)

    from health_research.ids import utcnow_iso

    bundle = _load_bundle(args.source)
    items = build_items(bundle)
    document = {
        "source": args.source_url,
        "generated_at": utcnow_iso(),
        "vendor": args.vendor,
        "items": items,
    }
    out = Path(args.output)
    out.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(document, separators=(",", ":")).encode("utf-8")
    if out.suffix == ".gz":
        # mtime=0 keeps rebuilds of an unchanged bundle byte-identical
        out.write_bytes(gzip.compress(payload, compresslevel=9, mtime=0))
    else:
        out.write_bytes(payload)
    print(f"{out}: {len(items)} items", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
