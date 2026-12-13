"""Verified-source datasets for G14 (parts prices) and G15 (fabs).

The repository never invents a price or a fabrication capability. Real
data is dropped at ``data/g14.json`` / ``data/g15.json`` with per-record
provenance: ``source_name``, ``source_url``, ``retrieved_on`` and
``verified``. A record that says ``verified=true`` without all three
source fields is rejected; a record that says ``verified=false`` is
carried as unverified and is never treated as a quote.

When the real file is missing the loader falls back to
``data/<dataset>.placeholder.json`` and reports
``UNVERIFIED_PLACEHOLDER``. Those placeholders are obviously fake on
purpose (ids such as ``PLACEHOLDER-1``, values such as ``0``/``999``),
so nobody can mistake them for a supplier quote.

Status semantics, applied per dataset file:

* ``VERIFIED`` - every supplied record has verified=true and provenance.
* ``PARTIAL`` - some supplied records are verified, some are not.
* ``UNVERIFIED_PLACEHOLDER`` - no supplied record is verified (this is
  also the status whenever the placeholder file is used).

Consumers must carry the status next to the data (API ``data_status``
field / header, UI "Unverified data" badge, verification report note).
Unverified records are never used to fill a price or capability: only
``verified=true`` records overlay the base catalog.
"""

from __future__ import annotations

import json
from datetime import date
from enum import StrEnum
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

__all__ = [
    "DATA_DIR",
    "DataStatus",
    "DatasetError",
    "FabDataset",
    "FabRecord",
    "PartDataset",
    "PartPriceRecord",
    "load_dataset",
    "worst_status",
]

REPO_ROOT = Path(__file__).resolve().parents[1]
DATA_DIR = REPO_ROOT / "data"


class DataStatus(StrEnum):
    """The three honest states a G14/G15 dataset can be in."""

    VERIFIED = "VERIFIED"
    PARTIAL = "PARTIAL"
    UNVERIFIED_PLACEHOLDER = "UNVERIFIED_PLACEHOLDER"


class DatasetError(RuntimeError):
    """The dataset cannot be read honestly; nothing may consume it."""


_RANK: dict[DataStatus, int] = {
    DataStatus.VERIFIED: 0,
    DataStatus.PARTIAL: 1,
    DataStatus.UNVERIFIED_PLACEHOLDER: 2,
}


def worst_status(*statuses: DataStatus) -> DataStatus:
    """The least-verified status among the inputs."""
    if not statuses:
        return DataStatus.UNVERIFIED_PLACEHOLDER
    return max(statuses, key=lambda status: _RANK[status])


class _ProvenancedRecord(BaseModel):
    """Fields every G14/G15 record carries next to its data."""

    model_config = ConfigDict(extra="forbid")

    source_name: str = ""
    source_url: str = ""
    retrieved_on: date | None = None
    verified: bool = False

    @field_validator("source_name", "source_url", mode="before")
    @classmethod
    def _strip_source_text(cls, value: Any) -> Any:
        return value.strip() if isinstance(value, str) else value

    @model_validator(mode="after")
    def _verified_needs_provenance(self) -> _ProvenancedRecord:
        if not self.verified:
            return self
        missing = [
            field
            for field in ("source_name", "source_url", "retrieved_on")
            if getattr(self, field) in (None, "")
        ]
        if missing:
            label = getattr(self, "id", "?")
            raise ValueError(
                f"record {label!r}: verified=true requires non-empty "
                f"{', '.join(missing)}"
            )
        return self


class PartPriceRecord(_ProvenancedRecord):
    """One G14 INR price for a ``parts.json`` id."""

    id: str = Field(min_length=1)
    price_inr: float = Field(ge=0)
    currency: Literal["INR"] = "INR"

    @field_validator("id")
    @classmethod
    def _id_not_blank(cls, value: str) -> str:
        text = value.strip()
        if not text:
            raise ValueError("id must be a non-empty string")
        return text


class FabRecord(_ProvenancedRecord):
    """One G15 fabrication directory entry with verified capabilities."""

    id: str = Field(min_length=1)
    name: str = Field(min_length=1)
    city: str = Field(min_length=1)
    state: str = Field(min_length=1)
    lat: float = Field(ge=-90, le=90)
    lng: float = Field(ge=-180, le=180)
    capabilities: list[str] = Field(min_length=1)
    layers: int | None = Field(default=None, ge=1)
    min_trace_mm: float | None = Field(default=None, ge=0)

    @field_validator("id", "name", "city", "state")
    @classmethod
    def _text_not_blank(cls, value: str) -> str:
        text = value.strip()
        if not text:
            raise ValueError("must be a non-empty string")
        return text

    @field_validator("capabilities")
    @classmethod
    def _capabilities_not_blank(cls, value: list[str]) -> list[str]:
        cleaned = [item.strip() for item in value]
        if any(not item for item in cleaned):
            raise ValueError("capabilities must be non-empty strings")
        return cleaned


class PartDataset(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: DataStatus
    records: list[PartPriceRecord] = Field(min_length=1)


class FabDataset(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: DataStatus
    records: list[FabRecord] = Field(min_length=1)


_MODELS: dict[str, type[PartDataset] | type[FabDataset]] = {
    "g14": PartDataset,
    "g15": FabDataset,
}


def _read_json(path: Path) -> dict[str, Any]:
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise DatasetError(f"{path}: not valid JSON ({exc})") from exc
    if not isinstance(raw, dict):
        raise DatasetError(
            f"{path}: the dataset must be a JSON object with 'status' and 'records'"
        )
    return raw


def _loc_path(loc: tuple[Any, ...]) -> str:
    text = ""
    for part in loc:
        if isinstance(part, int):
            text += f"[{part}]"
        else:
            text += (f".{part}" if text else str(part))
    return text or "<dataset>"


def _record_id(raw: dict[str, Any], loc: tuple[Any, ...]) -> str | None:
    if len(loc) < 2 or loc[0] != "records" or not isinstance(loc[1], int):
        return None
    try:
        record = raw["records"][loc[1]]
    except (KeyError, IndexError, TypeError):
        return None
    if isinstance(record, dict) and record.get("id"):
        return str(record["id"])
    return None


def _format_validation_error(
    path: Path,
    name: str,
    raw: dict[str, Any],
    exc: ValidationError,
) -> str:
    details: list[str] = []
    for error in exc.errors():
        loc = tuple(error.get("loc", ()))
        where = _loc_path(loc)
        record_id = _record_id(raw, loc)
        suffix = f" (id={record_id!r})" if record_id else ""
        message = str(error.get("msg", "invalid value")).removeprefix("Value error, ")
        details.append(f"{where}{suffix}: {message}")
    return f"{path}: invalid {name} record(s): " + "; ".join(details)


def _status_for(records: list[dict[str, Any]]) -> DataStatus:
    verified = sum(1 for record in records if record["verified"])
    if verified == len(records):
        return DataStatus.VERIFIED
    if verified:
        return DataStatus.PARTIAL
    return DataStatus.UNVERIFIED_PLACEHOLDER


def load_dataset(
    name: str,
    *,
    root: Path | None = None,
) -> tuple[list[dict[str, Any]], DataStatus]:
    """Read and validate ``<root>/<name>.json`` (or its placeholder).

    ``root`` defaults to the repository's ``data/`` directory. The
    placeholder is only consulted when the real file is absent; a real
    file that fails validation is an error, never silently replaced.
    """
    model = _MODELS.get(name)
    if model is None:
        raise ValueError(f"unknown dataset {name!r}; expected 'g14' or 'g15'")

    base = Path(root) if root is not None else DATA_DIR
    real = base / f"{name}.json"
    placeholder = base / f"{name}.placeholder.json"
    if real.exists():
        path = real
        is_placeholder = False
    elif placeholder.exists():
        path = placeholder
        is_placeholder = True
    else:
        raise DatasetError(
            f"{name}: no data file at {real} and no placeholder at {placeholder}"
        )

    raw = _read_json(path)
    try:
        parsed = model.model_validate(raw)
    except ValidationError as exc:
        raise DatasetError(_format_validation_error(path, name, raw, exc)) from exc

    records = [record.model_dump(mode="json") for record in parsed.records]
    computed = _status_for(records)

    if is_placeholder:
        if parsed.status is not DataStatus.UNVERIFIED_PLACEHOLDER:
            raise DatasetError(
                f"{path}: placeholder status must be "
                f"UNVERIFIED_PLACEHOLDER, got {parsed.status.value}"
            )
        if computed is not DataStatus.UNVERIFIED_PLACEHOLDER:
            raise DatasetError(
                f"{path}: placeholder records must all have verified=false"
            )
        return records, DataStatus.UNVERIFIED_PLACEHOLDER

    if parsed.status is not computed:
        raise DatasetError(
            f"{path}: declared status {parsed.status.value} does not match "
            f"the records ({computed.value}); fix the records or the status"
        )
    return records, computed
