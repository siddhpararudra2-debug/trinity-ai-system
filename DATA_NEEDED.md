# Verified source data needed (G14 / G15)

This repository does not invent real-looking prices or fabrication
capabilities. G14 (parts pricing) and G15 (fab search) are code-complete but
remain blocked until someone supplies data from a published, verifiable source.

Current shipped state: `.env.dummy` sets `TRINITY_DEMO_DATA=1` (loaded at
import by `src/core/config.py`), so out of the box `src/verified_data.py`
serves synthetic demo datasets (`data/g14.demo.json`, `data/g15.demo.json`,
`data/datasheets.demo.json`). The loader reports `DEMO`, the API returns
`data_status: "DEMO"`, and the UI shows a **`DEMO DATA (synthetic)`** badge.

Fallback without demo mode: when `TRINITY_DEMO_DATA` is removed/unset and
real `data/g14.json` / `data/g15.json` are absent, both datasets fall back to
`data/g14.placeholder.json` and `data/g15.placeholder.json` (`PLACEHOLDER-*`
ids, `0` / `999` values), the loader reports `UNVERIFIED_PLACEHOLDER`, and
the UI shows an **Unverified data** badge.

No audit notes for G14/G15 are stored at commit `49ef732`; that commit is the
offline-RAG work (`feat(rag): offline embeddings...`), not a G14/G15 audit.

## Step 1 - What the code reads

### G14 - parts prices

- **What the data is:** one INR price per part id already listed in
  `src/engines/parts/parts.json` (165 parts: MCUs, passives, sensors, power,
  connectors, etc.). The base catalog carries names, categories, BOM values and
  packages; it deliberately has no verified prices.
- **Real data file:** `data/g14.json`.
- **Consumers:**
  - `src/verified_data.py` - schema + loader (`load_dataset("g14")`).
  - `src/engines/parts/catalog.py` - `load_parts_with_status()` overlays only
    `verified=true` records by `id`; `PriceBook` reads `price_inr`,
    `last_updated_on` and `source`.
  - `src/engines/crosscheck/bom.py` - `export_priced_bom_csv()`.
  - `src/api/routes.py` - `/api/parts`, `/api/projects/{id}/bom.csv`,
    `/api/projects/{id}/bom.xlsx`, `/api/projects/{id}/bom-priced.csv`.
  - `frontend/app/parts-and-fabs/page.tsx` - parts table and priced BOM view.
- **Fields the code reads:** `id`, `price_inr`, `currency` (must be `INR`),
  `source_name`, `source_url`, `retrieved_on`, `verified`.
- **Matching rule:** the record `id` must equal a `parts.json` id exactly. A
  record for an unknown id is validated but never priced into the catalog.
- **Honesty rule:** parts without a verified record stay `no price`; they are
  never zeroed, estimated or copied from a similar part.

### G15 - fab capabilities

- **What the data is:** verified location and manufacturing capability for the
  fabrication shops already listed in `src/engines/parts/fabs.json` (15 base
  entries). The base directory has names/cities; `layers` and `min_trace_mm`
  are currently `null` because no verified fab data has been supplied.
- **Real data file:** `data/g15.json`.
- **Consumers:**
  - `src/verified_data.py` - schema + loader (`load_dataset("g15")`).
  - `src/engines/parts/catalog.py` - `load_fabs_with_status()` overlays only
    `verified=true` records by `id`; `search_fabs()` filters city/state,
    distance, `layers` and `min_trace_mm`.
  - `src/api/routes.py` - `/api/fabs`, `/api/fabs/search`.
  - `frontend/app/parts-and-fabs/page.tsx` - fabs table.
  - `src/engines/crosscheck/report.py` - report-level `data_status` note.
- **Fields the code reads:** `id`, `name`, `city`, `state`, `lat`, `lng`,
  `capabilities`, `layers`, `min_trace_mm`, `source_name`, `source_url`,
  `retrieved_on`, `verified`.
- **Null capabilities:** `layers: null` or `min_trace_mm: null` means the source
  did not state it. Such a fab cannot match a board that requires that value;
  this is honest, not a placeholder.
- **Coordinates:** use the fab's published address geocoded from that address,
  not a city centroid. A city centroid is not the fab premises and must not be
  marked verified.

## Step 2 - Schema contract

Implementation: `src/verified_data.py` (Pydantic v2 models). Top-level shape:

```json
{
  "status": "VERIFIED",
  "records": []
}
```

- `status` must be `VERIFIED`, `PARTIAL` or `UNVERIFIED_PLACEHOLDER`, and must
  match what the records actually say.
- Every record carries `source_name`, `source_url`, `retrieved_on`
  (`YYYY-MM-DD`) and `verified`.
- `verified: true` **requires** non-empty `source_name`, `source_url` and
  `retrieved_on`; otherwise validation fails with the record index/id and the
  missing field.
- `verified: false` records are carried but never used to fill a price or a fab
  capability.
- Real files are never silently replaced by placeholders: a malformed
  `data/g14.json` or `data/g15.json` is an error.

Status meanings:

| Status | Meaning |
|---|---|
| `VERIFIED` | every supplied record is verified and sourced |
| `PARTIAL` | some supplied records are verified; some are not |
| `UNVERIFIED_PLACEHOLDER` | fallback when `TRINITY_DEMO_DATA` is unset and real `g14.json`/`g15.json` are absent (or no supplied record is verified) |
| `DEMO` | synthetic demo datasets (`data/*.demo.json`) served when `TRINITY_DEMO_DATA=1` (shipped `.env.dummy` default) |

For G15 the API/UI status also considers coverage: a verified record for one
base fab out of fifteen produces `PARTIAL`, and each row carries its own
`data_status`.

## Step 3 - Handoff

### G14

- **Drop real data at:** `data/g14.json`
- **Required fields per record:**
  `id`, `price_inr` (number >= 0), `currency` (`"INR"`),
  `source_name`, `source_url`, `retrieved_on`, `verified`.
- **Accepted source types:**
  - manufacturer or authorized distributor published price list / product page
    with an INR price and a retrievable URL;
  - manufacturer datasheet that states an INR price (not a USD conversion);
  - government or public-procurement price list.
- **Not accepted:** memory, forum posts, screenshots without a URL, currency
  conversions, "approx" prices, or a price copied from a similar part.
- **Validate:**

  ```bash
  python scripts/validate-data.py g14 --require-real
  ```

### G15

- **Drop real data at:** `data/g15.json`
- **Required fields per record:**
  `id`, `name`, `city`, `state`, `lat`, `lng`, `capabilities` (non-empty list),
  `layers` (positive integer or `null`), `min_trace_mm` (number >= 0 or `null`),
  `source_name`, `source_url`, `retrieved_on`, `verified`.
- **Accepted source types:**
  - fab-published capability / DFM / price page;
  - manufacturer datasheet for the fab's process;
  - government or MSME/industry-association published listing;
  - official standard only where it states the capability (not as a proxy for a
    specific fab).
- **Not accepted:** directory scrapes with no capability detail, city-centroid
  coordinates presented as the fab's premises, or inferred layer/trace limits.
- **Validate:**

  ```bash
  python scripts/validate-data.py g15 --require-real
  ```

### Both datasets

```bash
python scripts/validate-data.py
python scripts/validate-data.py --require-real   # both must exist
```

The validator prints `VERIFIED`, `PARTIAL` or `UNVERIFIED_PLACEHOLDER`, the
record count and the file used; it exits non-zero on invalid data.

After dropping real files, run:

```bash
python -m pytest tests/test_verified_data_g14_g15.py -q
```

## Step 4 - Where the status is surfaced

- API: every `/api/parts`, `/api/fabs`, `/api/fabs/search`, BOM CSV/XLSX and
  `bom-priced.csv` row carries `data_status`; list/export responses also send
  the `X-Data-Status` header.
- UI: `frontend/components/trinity/DataStatusBadge.tsx` renders **`DEMO DATA (synthetic)`** in the shipped `.env.dummy` demo mode (`TRINITY_DEMO_DATA=1`, `data_status === 'DEMO'`), and **`Unverified data`** for non-verified fallback states (`UNVERIFIED_PLACEHOLDER`, `PARTIAL`, or unknown) whenever the status is not `VERIFIED`, on `/parts-and-fabs` (parts, BOM, fabs) and `/designs/view` (verification).
- Verification report: `assemble_report()` includes `data_status`; the rendered HTML shows a **DEMO DATA** notice in demo mode (`TRINITY_DEMO_DATA=1`, shipped default) and an **Unverified data** note in fallback states (`UNVERIFIED_PLACEHOLDER` / `PARTIAL`) when it is not `VERIFIED`. The current checks (C00-C11) do not consume G14/G15 price or fab data, so they never claim a price or fab choice is verified. A future check that consumes this data must gate its verdict on this status.

## Placeholders and demo datasets

`data/g14.demo.json`, `data/g15.demo.json`, and `data/datasheets.demo.json`
provide synthetic MVP demo records (`status: "DEMO"`) when `TRINITY_DEMO_DATA=1`
(the shipped `.env.dummy` default). `data/g14.placeholder.json` and
`data/g15.placeholder.json` contain four obviously fake records each, all
`verified: false`, used only as the `UNVERIFIED_PLACEHOLDER` fallback when
`TRINITY_DEMO_DATA` is removed and real `data/g14.json`/`data/g15.json` are
absent. Do not copy demo or placeholder values into a real file and flip
`verified`.
