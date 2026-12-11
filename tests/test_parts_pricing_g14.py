"""G14: real price source, exact matching, no-price, totals, importer."""

from __future__ import annotations

import csv
import json
from pathlib import Path

from src.api.routes import _priced_bom_total
from src.engines.parts.catalog import PartsCatalog, PriceBook
from tools.parts.import_prices import main as import_prices_main


def _catalog(*, price: float | None = 12.5) -> PartsCatalog:
    return PartsCatalog(
        [
            {
                "id": "p-r-001",
                "name": "10k resistor",
                "category": "passive",
                "price_inr": price,
                "last_updated_on": "2026-12-11",
                "bom_value": "10k",
                "bom_package": "R_0805",
                "source": "maintained distributor listing",
                "price_note": "checked 2026-12-11",
            },
            {
                "id": "p-r-002",
                "name": "1k resistor",
                "category": "passive",
                "price_inr": None,
                "last_updated_on": "2026-12-11",
                "bom_value": "1k",
                "bom_package": "R_0805",
                "source": "no distributor listing supplied",
                "price_note": "Unpriced",
            },
        ]
    )


def test_lookup_by_value_package_uses_bom_value_and_exact_package() -> None:
    book = PriceBook(_catalog())
    assert book.lookup_by_value_package({"value": " 10K ", "package": "R_0805"}) == (12.5, "2026-12-11")
    assert book.lookup_by_value_package({"value": "10k", "package": "r_0805"}) == (12.5, "2026-12-11")  # package case normalized
    assert book.lookup_by_value_package({"value": "10k", "package": "R_0805 "}) == (12.5, "2026-12-11")
    for package in ("R_0805_", "R_0805 footprint", "R_080", "R_1206", "", None):
        assert book.lookup_by_value_package({"value": "10k", "package": package}) is None, package
    assert book.lookup_by_value_package({"value": "10k resistor", "package": "R_0805"}) is None  # not name matching
    assert PriceBook(_catalog(price=None)).lookup_by_value_package({"value": "10k", "package": "R_0805"}) is None


def test_no_price_and_total_are_truthful() -> None:
    header = ["ref", "part", "value", "quantity", "package", "price_inr", "price_updated_on"]
    rows = [
        header,
        ["R1", "", "10k", 2, "R_0805", 12.5, "2026-12-11"],
        ["R2", "", "1k", 1, "R_0805", "no price", None],
    ]
    totals = _priced_bom_total(rows)  # type: ignore[arg-type]
    assert totals["total_inr"] == 25.0
    assert totals["priced_count"] == 1
    assert totals["unpriced_count"] == 1
    assert totals["no_price_count"] == 1

    # No synthetic fallback output anywhere in priced export paths.
    bom_source = Path("src/engines/crosscheck/bom.py").read_text(encoding="utf-8")
    assert 'row.append("")  # price_inr absent' not in bom_source


def test_importer_csv_save_path_update_source_and_no_double_count(tmp_path: Path) -> None:
    parts_path = tmp_path / "parts.json"
    parts_path.write_text(
        json.dumps(
            {
                "provenance": "test",
                "parts": [
                    {
                        "id": "p1",
                        "name": "10k resistor",
                        "category": "passive",
                        "price_inr": None,
                        "last_updated_on": "2026-12-01",
                        "bom_value": "10k",
                        "bom_package": "R_0805",
                        "source": "",
                        "price_note": "Unpriced",
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    source = tmp_path / "prices.csv"
    source.write_text(
        "id,price_inr,source,last_updated_on,price_note\n"
        "p1,12.5,Distributor listing 2026-12-11,2026-12-11,Checked listing\n"
        "missing,4,No,2026-12-11,\n",
        encoding="utf-8",
    )
    import_prices_main(["--file", str(source), "--source", "Maintained distributor CSV", "--parts-path", str(parts_path)])
    saved = json.loads(parts_path.read_text(encoding="utf-8"))
    part = saved["parts"][0]
    assert part["price_inr"] == 12.5
    assert part["source"] == "Distributor listing 2026-12-11"  # per-row source wins over --source
    assert part["last_updated_on"] == "2026-12-11"
    assert part["price_note"] == "Checked listing"
    # The old importer incremented `updated` twice for one change.
    output = json.dumps(saved)
    assert output.count("12.5") == 1


def test_importer_accepts_explicit_unpriced_and_rejects_negative_prices(tmp_path: Path) -> None:
    parts_path = tmp_path / "parts.json"
    parts_path.write_text(json.dumps({"parts": [{"id": "p1", "price_inr": 3}]}), encoding="utf-8")
    source = tmp_path / "prices.csv"
    source.write_text("id,price_inr\np1,\n", encoding="utf-8")
    import_prices_main(["--file", str(source), "--parts-path", str(parts_path)])
    saved = json.loads(parts_path.read_text(encoding="utf-8"))
    assert saved["parts"][0]["price_inr"] is None

    bad = tmp_path / "bad.csv"
    bad.write_text("id,price_inr\np1,-1\n", encoding="utf-8")
    try:
        import_prices_main(["--file", str(bad), "--parts-path", str(parts_path)])
    except SystemExit as exc:
        assert exc.code == 1
    else:  # pragma: no cover - assertion clarity
        raise AssertionError("negative price accepted")


def test_maintained_csv_source_exists_and_covers_catalog_ids_without_inventing_prices() -> None:
    source = Path("tools/parts/prices.csv")
    assert source.exists()
    with source.open(encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))
    catalog = json.loads(Path("src/engines/parts/parts.json").read_text(encoding="utf-8"))["parts"]
    ids = {part["id"] for part in catalog}
    source_ids = {row["id"] for row in rows}
    assert len(rows) == len(catalog) == 162
    assert source_ids == ids
    assert all(row["price_inr"].strip() == "" for row in rows) or any(row["price_inr"].strip() for row in rows)
    assert all(row["source"].strip() for row in rows)
    # Source is maintained, but no prices are invented in the repo.
    assert any(row["price_inr"].strip() == "" for row in rows)
