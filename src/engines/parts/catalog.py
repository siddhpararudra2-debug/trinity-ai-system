"""The India parts/fabs catalog (M24): priced catalogs loaded strictly.

Every part in ``parts.json`` is a committed, hand-catalogued India
price point and every fab a directory listing. Prices are INR; a null
price is explicitly unpriced (never a guess), a stated price carries
its ``last_updated_on`` provenance. Optional ``aliases`` and
``datasheet`` facts (voltage range, pin count, package) live on the
same catalog entry so verification reads one source of truth. The
loader refuses anything it cannot read back — unknown keys, non-ISO
dates, duplicate ids, non-INR or negative prices, malformed datasheet
facts or aliases — so BOM pricing and datasheet checks only ever state
what the catalog states.

Fabs are a directory listing with capabilities; nothing books or emails
one. The `enclosure`/`pcb`/`cad` capability names are the honest set —
no fab claims a capability it does not hold.
"""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

from src.verified_data import DataStatus, load_dataset

__all__ = [
    "PartsCatalog",
    "PriceBook",
    "fabrications",
    "fabs_data_status",
    "load_fabs",
    "load_fabs_with_status",
    "load_parts",
    "load_parts_with_status",
    "parts_data_status",
    "price_table",
    "search_fabs",
]

PARTS_FILENAME = "parts.json"
FABS_FILENAME = "fabs.json"

_PARTS_DIR = Path(__file__).resolve().parent
_PARTS_PATH = _PARTS_DIR / PARTS_FILENAME
_FABS_PATH = _PARTS_DIR / FABS_FILENAME

_PART_REQUIRED_KEYS = {
    "id",
    "name",
    "category",
    "price_inr",
    "last_updated_on",
    "bom_value",
    "bom_package",
    "source",
    "price_note",
}
_PART_OPTIONAL_KEYS = {"aliases", "datasheet"}
_PART_KEYS = _PART_REQUIRED_KEYS | _PART_OPTIONAL_KEYS
_DATASHEET_KEYS = {"voltage_range_v", "pin_count", "package"}
_FAB_KEYS = {
    "id",
    "name",
    "city",
    "state",
    "lat",
    "lng",
    "capabilities",
    "layers",
    "min_trace_mm",
}


class CatalogError(RuntimeError):
    """The catalog cannot be read honestly; nothing may price from it."""


def _iso_date(value: Any, context: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise CatalogError(f"{context}: last_updated_on must be an ISO date string")
    text = value.strip()
    # Valid ISO date YYYY-MM-DD; verify shape and plausible ranges.
    parts = text.split("-")
    if len(parts) != 3 or any(not p.isdigit() for p in parts):
        raise CatalogError(f"{context}: {value!r} is not an ISO date")
    year, month, day = (int(p) for p in parts)
    if not (1 <= month <= 12 and 1 <= day <= 31 and 2000 <= year <= 2100):
        raise CatalogError(f"{context}: {value!r} is not a plausible ISO date")
    return text


def _check_keys(
    entry: dict[str, Any],
    allowed: set[str],
    context: str,
    *,
    required: set[str] | None = None,
) -> None:
    required = allowed if required is None else required
    extra = sorted(set(entry) - allowed)
    missing = sorted(required - set(entry))
    if extra or missing:
        raise CatalogError(
            f"{context}: entry keys {sorted(entry)} != {sorted(allowed)}"
            f"{' (extra ' + ', '.join(extra) + ')' if extra else ''}"
            f"{' (missing ' + ', '.join(missing) + ')' if missing else ''}"
        )


def _check_aliases(value: Any, context: str) -> list[str]:
    if not isinstance(value, list) or not value:
        raise CatalogError(f"{context}: aliases must be a non-empty list of strings")
    aliases: list[str] = []
    seen: set[str] = set()
    for alias in value:
        if not isinstance(alias, str) or not alias.strip():
            raise CatalogError(f"{context}: every alias must be a non-empty string")
        cleaned = alias.strip()
        key = cleaned.lower()
        if key in seen:
            raise CatalogError(f"{context}: duplicate alias '{cleaned}'")
        seen.add(key)
        aliases.append(cleaned)
    return aliases


def _check_datasheet(value: Any, context: str) -> dict[str, Any]:
    if not isinstance(value, dict) or not value:
        raise CatalogError(f"{context}: datasheet must be a non-empty object")
    extra = sorted(set(value) - _DATASHEET_KEYS)
    if extra:
        raise CatalogError(
            f"{context}: unknown datasheet keys {extra}; allowed {sorted(_DATASHEET_KEYS)}"
        )
    datasheet: dict[str, Any] = {}
    if "voltage_range_v" in value:
        raw_range = value["voltage_range_v"]
        if not isinstance(raw_range, (list, tuple)) or len(raw_range) != 2:
            raise CatalogError(
                f"{context}: datasheet.voltage_range_v must be [min, max]"
            )
        low, high = raw_range
        if (
            isinstance(low, bool)
            or isinstance(high, bool)
            or not isinstance(low, (int, float))
            or not isinstance(high, (int, float))
            or not math.isfinite(float(low))
            or not math.isfinite(float(high))
            or float(low) > float(high)
        ):
            raise CatalogError(
                f"{context}: datasheet.voltage_range_v must be finite numbers with min <= max"
            )
        datasheet["voltage_range_v"] = [float(low), float(high)]
    if "pin_count" in value:
        pin_count = value["pin_count"]
        if (
            isinstance(pin_count, bool)
            or not isinstance(pin_count, int)
            or pin_count < 1
        ):
            raise CatalogError(f"{context}: datasheet.pin_count must be a positive integer")
        datasheet["pin_count"] = pin_count
    if "package" in value:
        package = value["package"]
        if not isinstance(package, str) or not package.strip():
            raise CatalogError(f"{context}: datasheet.package must be a non-empty string")
        datasheet["package"] = package.strip()
    return datasheet


def _load_json(path: Path, kind: str) -> dict[str, Any]:
    if not path.exists():
        raise CatalogError(f"{kind} catalog missing at {path}")
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise CatalogError(f"{path}: not valid JSON ({exc})") from exc
    if not isinstance(raw, dict):
        raise CatalogError(f"{path}: the {kind} catalog is an object")
    for key in ("provenance", "updated_on"):
        if not isinstance(raw.get(key), str) or not raw[key].strip():
            raise CatalogError(f"{path}: '{key}' must be a non-empty string")
    entries = raw.get(kind)
    if not isinstance(entries, list) or not entries:
        raise CatalogError(f"{path}: '{kind}' must be a non-empty list")
    return raw


class PartsCatalog:
    """The strict parts table: `{id, name, category, price_inr,
    last_updated_on}`; a null price is explicitly unpriced."""

    def __init__(self, entries: list[dict[str, Any]]) -> None:
        self._entries = entries
        self._by_id = {e["id"]: e for e in entries}

    def __len__(self) -> int:
        return len(self._entries)

    def entries(self) -> list[dict[str, Any]]:
        return [dict(e) for e in self._entries]

    def get(self, part_id: str) -> dict[str, Any] | None:
        entry = self._by_id.get(part_id)
        return dict(entry) if entry is not None else None

    def by_category(self, category: str) -> list[dict[str, Any]]:
        return [e for e in self.entries() if e["category"] == category]

    def categories(self) -> list[str]:
        return sorted({e["category"] for e in self._entries})

    def priced(self) -> list[dict[str, Any]]:
        return [e for e in self.entries() if e["price_inr"] is not None]

    def unpriced(self) -> list[dict[str, Any]]:
        return [e for e in self.entries() if e["price_inr"] is None]


class PriceBook:
    """Catalog prices keyed by any trusted parts-catalog value.

    ``part``, ``value``, and ``ref`` are tried in that order — first
    match wins — with case-insensitive text. The book only ever states
    what a catalog entry stated: an unpriced catalog entry and an
    unmatched line are both explicitly absent (``None``), never
    presumed or invented.
    """

    def __init__(self, catalog: PartsCatalog) -> None:
        self._catalog = catalog
        self._book: dict[str, tuple[float, str]] = {}
        self._by_name: dict[str, tuple[float, str]] = {}
        for entry in catalog.priced():
            price = float(entry["price_inr"])
            updated = str(entry["last_updated_on"])
            self._book[entry["id"].lower()] = (price, updated)
            self._by_name[entry["name"].lower()] = (price, updated)

    def lookup(self, line: dict[str, Any]) -> tuple[float, str] | None:
        for key in ("part", "value", "ref"):
            candidate = line.get(key)
            if not candidate:
                continue
            normalized = str(candidate).strip().lower()
            if normalized in self._book:
                return self._book[normalized]
            if normalized in self._by_name:
                return self._by_name[normalized]
        return None

    def lookup_by_value_package(self, line: dict[str, Any]) -> tuple[float, str] | None:
        """Match catalog ``bom_value`` + exact ``bom_package``; priced only.

        Both value and package must match. Package checks are exact, not
        substring; value matching is case-insensitive and whitespace-trimmed.
        An unpriced match returns ``None`` just like no match; callers render
        ``no price`` rather than inventing a quote.
        """
        value = str(line.get("value", "") or "").strip().lower()
        package = str(line.get("package", "") or "").strip().lower()
        if not value or not package:
            return None

        for entry in self._catalog.priced():
            bom_value = str(entry.get("bom_value") or "").strip().lower()
            bom_package = str(entry.get("bom_package") or "").strip().lower()
            if value != bom_value or package != bom_package:
                continue
            hit = self._book.get(entry["id"].lower())
            if hit:
                return hit
        return None

    def catalog(self) -> PartsCatalog:
        return self._catalog





def _load_parts_catalog(path: Path | None = None) -> PartsCatalog:
    """The committed parts table, loaded strictly.

    Refusals name the entry: unknown keys, non-ISO dates, duplicate
    ids, non-INR or negative prices, empty names/categories.
    """
    raw = _load_json(path or _PARTS_PATH, "parts")
    entries: list[dict[str, Any]] = []
    seen: set[str] = set()
    for index, entry in enumerate(raw["parts"]):
        context = f"{path or _PARTS_PATH}: parts[{index}]"
        if not isinstance(entry, dict):
            raise CatalogError(f"{context}: not an object")
        _check_keys(entry, _PART_KEYS, context, required=_PART_REQUIRED_KEYS)
        pid = entry["id"]
        if not isinstance(pid, str) or not pid.strip():
            raise CatalogError(f"{context}: id must be a non-empty string")
        if pid in seen:
            raise CatalogError(f"{context}: duplicate id '{pid}'")
        seen.add(pid)
        if not isinstance(entry["name"], str) or not entry["name"].strip():
            raise CatalogError(f"{context}: name must be a non-empty string")
        if not isinstance(entry["category"], str) or not entry["category"].strip():
            raise CatalogError(f"{context}: category must be a non-empty string")
        price = entry["price_inr"]
        if price is not None:
            if isinstance(price, bool) or not isinstance(price, (int, float)):
                raise CatalogError(
                    f"{context}: price_inr must be a number (INR) or null, got {type(price).__name__}"
                )
            if float(price) < 0:
                raise CatalogError(f"{context}: price_inr {price} is negative")
        updated = _iso_date(entry["last_updated_on"], context)
        parsed = {
            "id": pid,
            "name": entry["name"].strip(),
            "category": entry["category"].strip(),
            "price_inr": None if price is None else float(price),
            "last_updated_on": updated,
            "bom_value": entry.get("bom_value"),
            "bom_package": entry.get("bom_package"),
            "source": entry.get("source", ""),
            "price_note": entry.get("price_note", ""),
        }
        if "aliases" in entry:
            parsed["aliases"] = _check_aliases(entry["aliases"], context)
        if "datasheet" in entry:
            parsed["datasheet"] = _check_datasheet(entry["datasheet"], context)
        entries.append(parsed)
    return PartsCatalog(entries)


def parts_data_status() -> DataStatus:
    """The G14 dataset status without touching the parts catalog."""
    _, status = load_dataset("g14")
    return status


def load_parts_with_status(
    path: Path | None = None,
) -> tuple[PartsCatalog, DataStatus]:
    """The parts table plus the G14 price-data status.

    Only ``verified=true`` G14 records overlay the catalog; an
    unverified record never becomes a price. The status describes the
    supplied price data, so a fully verified partial price list is
    ``VERIFIED`` while every part it does not name stays explicitly
    unpriced.
    """
    catalog = _load_parts_catalog(path)
    records, status = load_dataset("g14")
    verified = {record["id"]: record for record in records if record["verified"]}
    if verified:
        entries = catalog.entries()
        for entry in entries:
            record = verified.get(entry["id"])
            if record is None:
                continue
            entry["price_inr"] = float(record["price_inr"])
            entry["last_updated_on"] = str(record["retrieved_on"])
            entry["source"] = record["source_name"]
            entry["price_note"] = f"Verified source: {record['source_name']}"
        catalog = PartsCatalog(entries)
    return catalog, status


def load_parts(path: Path | None = None) -> PartsCatalog:
    """The parts table; callers that expose data also read the status."""
    return load_parts_with_status(path)[0]


def fabrications(catalog: PartsCatalog, path: Path | None = None) -> list[dict[str, Any]]:
    """The priced part base resolved to INR quotes: entry plus its
    provenance. Pricing rides the catalog; a null price states None
    with its date — absent elsewhere, never zeroed or guessed."""
    book = PriceBook(catalog)
    rows: list[dict[str, Any]] = []
    for entry in catalog.entries():
        hit = book.lookup(entry)
        rows.append(
            {
                "id": entry["id"],
                "name": entry["name"],
                "category": entry["category"],
                "price_inr": hit[0] if hit else None,
                "price_updated_on": hit[1] if hit else entry["last_updated_on"],
                "provenance": hit is not None,
            }
        )
    return rows


def price_table(catalog: PartsCatalog, path: Path | None = None) -> list[dict[str, Any]]:
    """One row per named part: the BOM-price contract (price or null,
    plus the date the price was last stated)."""
    return fabrications(catalog, path)


def _load_fabs_catalog(path: Path | None = None) -> list[dict[str, Any]]:
    """Fab directory + location + mfg capabilities; no booking/lead-time."""
    raw = _load_json(path or _FABS_PATH, "fabs")
    fabs: list[dict[str, Any]] = []
    seen: set[str] = set()
    for index, entry in enumerate(raw["fabs"]):
        context = f"{path or _FABS_PATH}: fabs[{index}]"
        if not isinstance(entry, dict):
            raise CatalogError(f"{context}: not an object")
        _check_keys(entry, _FAB_KEYS, context)
        fid = entry["id"]
        if not isinstance(fid, str) or not fid.strip():
            raise CatalogError(f"{context}: id must be a non-empty string")
        if fid in seen:
            raise CatalogError(f"{context}: duplicate id '{fid}'")
        seen.add(fid)
        for key in ("name", "city", "state"):
            if not isinstance(entry[key], str) or not entry[key].strip():
                raise CatalogError(f"{context}: {key} must be a non-empty string")
        for key in ("lat", "lng"):
            value = entry[key]
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise CatalogError(f"{context}: {key} must be a number")
        caps = entry["capabilities"]
        if not isinstance(caps, list) or not caps or any(
            not isinstance(c, str) or not c.strip() for c in caps
        ):
            raise CatalogError(f"{context}: capabilities must be a non-empty list of strings")

        layers = entry.get("layers")
        if layers is not None and (
            isinstance(layers, bool) or not isinstance(layers, int) or layers < 1
        ):
            raise CatalogError(f"{context}: layers must be a positive integer or null")
        min_trace = entry.get("min_trace_mm")
        if min_trace is not None and (
            isinstance(min_trace, bool)
            or not isinstance(min_trace, (int, float))
            or float(min_trace) < 0
        ):
            raise CatalogError(f"{context}: min_trace_mm must be a non-negative number or null")

        fabs.append(
            {
                "id": fid,
                "name": entry["name"].strip(),
                "city": entry["city"].strip(),
                "state": entry["state"].strip(),
                "lat": float(entry["lat"]),
                "lng": float(entry["lng"]),
                "capabilities": [c.strip() for c in caps],
                "layers": layers,
                "min_trace_mm": None if min_trace is None else float(min_trace),
            }
        )
    return fabs


def fabs_data_status() -> DataStatus:
    """The status of the fab rows the API/UI would actually show."""
    _, status = load_fabs_with_status()
    return status


def load_fabs_with_status(
    path: Path | None = None,
    *,
    dataset_root: Path | None = None,
) -> tuple[list[dict[str, Any]], DataStatus]:
    """The fab directory plus the G15 capability-data status.

    The committed ``fabs.json`` stays the base directory (names and
    locations). Only ``verified=true`` G15 records overlay capability
    fields; a verified record for a new id is appended. Every row
    carries ``data_status``, and the returned dataset status is the
    worst row: ``VERIFIED`` only when every shown fab is backed by a
    verified record, ``PARTIAL`` when some are, and
    ``UNVERIFIED_PLACEHOLDER`` when none are.
    """
    fabs = _load_fabs_catalog(path)
    records, _ = load_dataset("g15", root=dataset_root)
    verified = {record["id"]: record for record in records if record["verified"]}
    seen: set[str] = set()

    for fab in fabs:
        seen.add(fab["id"])
        record = verified.get(fab["id"])
        if record is None:
            fab["data_status"] = DataStatus.UNVERIFIED_PLACEHOLDER.value
            continue
        for key in (
            "name",
            "city",
            "state",
            "lat",
            "lng",
            "capabilities",
            "layers",
            "min_trace_mm",
        ):
            fab[key] = record[key]
        fab["data_status"] = DataStatus.VERIFIED.value

    for record_id, record in verified.items():
        if record_id in seen:
            continue
        fabs.append(
            {
                "id": record["id"],
                "name": record["name"],
                "city": record["city"],
                "state": record["state"],
                "lat": record["lat"],
                "lng": record["lng"],
                "capabilities": list(record["capabilities"]),
                "layers": record["layers"],
                "min_trace_mm": record["min_trace_mm"],
                "data_status": DataStatus.VERIFIED.value,
            }
        )

    verified_rows = sum(
        1 for fab in fabs if fab["data_status"] == DataStatus.VERIFIED.value
    )
    if verified_rows == len(fabs):
        status = DataStatus.VERIFIED
    elif verified_rows:
        status = DataStatus.PARTIAL
    else:
        status = DataStatus.UNVERIFIED_PLACEHOLDER
    return fabs, status


def load_fabs(path: Path | None = None) -> list[dict[str, Any]]:
    """The fab directory rows; callers that expose data also read the status."""
    return load_fabs_with_status(path)[0]


def _norm_text(value: str) -> str:
    return value.strip().lower()


def _haversine_km(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    """Great-circle distance in km (haversine; no network/geocoding)."""
    import math

    radius_km = 6371.0088
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlambda = math.radians(lng2 - lng1)
    a = math.sin(dphi / 2) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(dlambda / 2) ** 2
    return 2 * radius_km * math.asin(min(1.0, math.sqrt(a)))


def search_fabs(
    *,
    city: str | None = None,
    state: str | None = None,
    lat: float | None = None,
    lng: float | None = None,
    distance_km: float | None = None,
    layers: int | None = None,
    min_trace_mm: float | None = None,
    required_layers: int | None = None,
    required_min_trace_mm: float | None = None,
    fabs: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """Filter fabs by city/state, radius from coordinates, and board needs.

    ``layers`` (or ``required_layers``) is the board's required copper-layer
    count; a fab with unknown or fewer layers cannot match. ``min_trace_mm``
    (or ``required_min_trace_mm``) is the board's narrowest trace; a fab
    with unknown or coarser minimum trace cannot match. City matching is
    case-insensitive; city or distance can narrow results independently.
    """
    source = fabs if fabs is not None else load_fabs()
    needed_layers = required_layers if required_layers is not None else layers
    needed_min_trace = required_min_trace_mm if required_min_trace_mm is not None else min_trace_mm
    if needed_layers is not None and (isinstance(needed_layers, bool) or needed_layers < 1):
        raise CatalogError("layers/required_layers must be a positive integer")
    if needed_min_trace is not None and needed_min_trace < 0:
        raise CatalogError("min_trace_mm/required_min_trace_mm must be non-negative")
    if distance_km is not None:
        if distance_km < 0:
            raise CatalogError("distance_km must be non-negative")
        if lat is None or lng is None:
            raise CatalogError("distance search requires lat and lng coordinates")

    matched: list[dict[str, Any]] = []
    for fab in source:
        if city and _norm_text(str(fab.get("city", ""))) != _norm_text(city):
            continue
        if state and _norm_text(str(fab.get("state", ""))) != _norm_text(state):
            continue
        if distance_km is not None:
            distance = _haversine_km(
                float(lat), float(lng), float(fab.get("lat", 0.0)), float(fab.get("lng", 0.0))
            )
            if distance > distance_km:
                continue
            fab = {**fab, "distance_km": round(distance, 3)}
        if needed_layers is not None:
            available_layers = fab.get("layers")
            if available_layers is None or int(available_layers) < int(needed_layers):
                continue
        if needed_min_trace is not None:
            available_min_trace = fab.get("min_trace_mm")
            if available_min_trace is None or float(available_min_trace) > float(needed_min_trace):
                continue
        matched.append(fab)
    return matched
