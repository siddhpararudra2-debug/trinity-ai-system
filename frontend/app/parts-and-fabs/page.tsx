'use client';

import { useEffect, useMemo, useState } from 'react';

import DataStatusBadge from '@/components/trinity/DataStatusBadge';

const API = process.env.NEXT_PUBLIC_TRINITY_API_URL ?? 'http://localhost:8000/api';

type Part = {
  id: string;
  name: string;
  category?: string;
  price_inr?: number | null;
  last_updated_on?: string;
  bom_value?: string | null;
  bom_package?: string | null;
  source?: string;
  price_note?: string;
  data_status?: string;
};
type Fab = {
  id: string;
  name: string;
  city: string;
  state?: string;
  lat?: number;
  lng?: number;
  capabilities?: string[];
  layers?: number | null;
  min_trace_mm?: number | null;
  distance_km?: number;
  data_status?: string;
};
type BomMeta = { totalInr: string; unpricedCount: string };

function normalize(value: unknown) { return String(value ?? '').trim().toLowerCase(); }
function money(value: number | string | null | undefined) {
  if (value === 'no price') return 'no price';
  if (value === null || value === undefined || value === '') return 'no price';
  const number = Number(value);
  return Number.isFinite(number) ? `₹${number.toFixed(2)}` : 'no price';
}

function parseCsv(text: string): string[][] {
  const rows: string[][] = [];
  let row: string[] = [];
  let field = '';
  let quoted = false;
  for (let i = 0; i < text.length; i += 1) {
    const char = text[i];
    if (quoted) {
      if (char === '"' && text[i + 1] === '"') { field += '"'; i += 1; }
      else if (char === '"') quoted = false;
      else field += char;
    } else if (char === '"') quoted = true;
    else if (char === ',') { row.push(field); field = ''; }
    else if (char === '\n') { row.push(field); rows.push(row); row = []; field = ''; }
    else if (char !== '\r') field += char;
  }
  if (field || row.length) { row.push(field); rows.push(row); }
  return rows;
}

async function checkedJson(response: Response): Promise<unknown> {
  if (!response.ok) throw new Error(`Request failed (${response.status})`);
  return response.json();
}

export default function PartsFabsBrowser() {
  const [parts, setParts] = useState<Part[]>([]);
  const [fabs, setFabs] = useState<Fab[]>([]);
  const [partsQuery, setPartsQuery] = useState('');
  const [fabCity, setFabCity] = useState('');
  const [fabState, setFabState] = useState('');
  const [originLat, setOriginLat] = useState('');
  const [originLng, setOriginLng] = useState('');
  const [distanceKm, setDistanceKm] = useState('');
  const [requiredLayers, setRequiredLayers] = useState('');
  const [minTrace, setMinTrace] = useState('');
  const [fabResults, setFabResults] = useState<Fab[] | null>(null);
  const [recordId, setRecordId] = useState('');
  const [bomRows, setBomRows] = useState<string[][]>([]);
  const [bomMeta, setBomMeta] = useState<BomMeta | null>(null);
  const [bomStatus, setBomStatus] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    let active = true;
    async function load() {
      try {
        const [partRows, fabRows] = await Promise.all([
          checkedJson(await fetch(`${API}/parts`, { cache: 'no-store' })).then((v) => v as Part[]),
          checkedJson(await fetch(`${API}/fabs`, { cache: 'no-store' })).then((v) => v as Fab[]),
        ]);
        if (!active) return;
        setParts(Array.isArray(partRows) ? partRows : []);
        setFabs(Array.isArray(fabRows) ? fabRows : []);
      } catch (e) {
        if (active) setError(e instanceof Error ? e.message : 'Could not load catalog');
      }
    }
    void load();
    return () => { active = false; };
  }, []);

  const filteredParts = useMemo(() => {
    const needle = normalize(partsQuery);
    if (!needle) return parts;
    return parts.filter((part) => [
      part.id, part.name, part.category, part.bom_value, part.bom_package, part.source, part.price_note,
    ].some((value) => normalize(value).includes(needle)));
  }, [parts, partsQuery]);

  async function searchFabs() {
    setBusy(true);
    setError(null);
    try {
      const params = new URLSearchParams();
      if (fabCity.trim()) params.set('city', fabCity.trim());
      if (fabState.trim()) params.set('state', fabState.trim());
      if (originLat.trim()) params.set('lat', originLat.trim());
      if (originLng.trim()) params.set('lng', originLng.trim());
      if (distanceKm.trim()) params.set('distance_km', distanceKm.trim());
      if (requiredLayers.trim()) params.set('layers', requiredLayers.trim());
      if (minTrace.trim()) params.set('min_trace_mm', minTrace.trim());
      const query = params.toString();
      const rows = await checkedJson(await fetch(`${API}/fabs/search${query ? `?${query}` : ''}`, { cache: 'no-store' })) as Fab[];
      setFabResults(rows);
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Fab search failed');
    } finally { setBusy(false); }
  }

  async function loadPricedBom() {
    if (!recordId.trim()) return;
    setBusy(true);
    setError(null);
    try {
      const response = await fetch(`${API}/projects/${encodeURIComponent(recordId.trim())}/bom-priced.csv`, { cache: 'no-store' });
      if (!response.ok) throw new Error(`BOM request failed (${response.status})`);
      const text = await response.text();
      setBomRows(parseCsv(text));
      setBomStatus(response.headers.get('X-Data-Status'));
      setBomMeta({
        totalInr: response.headers.get('X-Total-Price-Inr') ?? '0',
        unpricedCount: response.headers.get('X-Unpriced-Count') ?? '0',
      });
    } catch (e) {
      setBomStatus(null);
      setError(e instanceof Error ? e.message : 'BOM export failed');
    } finally { setBusy(false); }
  }

  const shownFabs = fabResults ?? fabs;
  const fabsStatus = shownFabs[0]?.data_status ?? fabs[0]?.data_status;
  const bomHeader = bomRows[0] ?? [];
  const priceColumn = bomHeader.indexOf('price_inr');

  return (
    <main className="section-sm">
      <div className="container" style={{ display: 'grid', gap: 32 }}>
        <header>
          <p className="eyebrow">Parts &amp; fabs</p>
          <h1>Parts, priced BOM, fabrication matching</h1>
          <p className="lede">Search the real catalog; unpriced parts say <b>no price</b>, never blank. Fab matching uses location + verified capabilities.</p>
        </header>

        {error && <p className="ws-error">{error}</p>}

        <section aria-labelledby="parts-title">
          <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
            <h2 id="parts-title" style={{ margin: 0 }}>Searchable parts table</h2>
            {parts.length > 0 && <DataStatusBadge status={parts[0]?.data_status} testId="parts-data-status" />}
          </div>
          <input className="ws-input" value={partsQuery} onChange={(e) => setPartsQuery(e.target.value)} placeholder="Search name, value, package, source…" />
          <p className="ws-empty">{filteredParts.length} of {parts.length} parts</p>
          <div style={{ overflowX: 'auto' }}>
            <table>
              <thead><tr>{['id','name','category','bom_value','bom_package','price_inr','last_updated_on','source'].map((c) => <th key={c}>{c}</th>)}</tr></thead>
              <tbody>
                {filteredParts.slice(0, 200).map((part) => (
                  <tr key={part.id}>
                    <td>{part.id}</td><td>{part.name}</td><td>{part.category ?? ''}</td>
                    <td>{part.bom_value ?? 'no value'}</td><td>{part.bom_package ?? ''}</td>
                    <td>{part.price_inr == null ? 'no price' : money(part.price_inr)}</td>
                    <td>{part.last_updated_on ?? ''}</td><td>{part.source ?? ''}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>

        <section aria-labelledby="bom-title">
          <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
            <h2 id="bom-title" style={{ margin: 0 }}>Priced BOM view</h2>
            {bomMeta && <DataStatusBadge status={bomStatus} testId="bom-data-status" />}
          </div>
          <div className="ws-form">
            <input className="ws-input" value={recordId} onChange={(e) => setRecordId(e.target.value)} placeholder="record_id" />
            <button className="btn-generate" type="button" onClick={() => void loadPricedBom()} disabled={busy || !recordId.trim()}>LOAD PRICED BOM</button>
          </div>
          {bomMeta && <p><b>Total (INR):</b> ₹{Number(bomMeta.totalInr).toFixed(2)} · <b>No-price lines:</b> {bomMeta.unpricedCount}</p>}
          {bomRows.length > 0 && (
            <div style={{ overflowX: 'auto' }}>
              <table>
                <thead><tr>{bomHeader.map((c) => <th key={c}>{c}</th>)}</tr></thead>
                <tbody>{bomRows.slice(1).map((row, i) => (
                  <tr key={i}>{row.map((cell, j) => (
                    <td key={j}>{j === priceColumn ? money(cell) : cell}</td>
                  ))}</tr>
                ))}</tbody>
              </table>
            </div>
          )}
        </section>

        <section aria-labelledby="fabs-title">
          <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
            <h2 id="fabs-title" style={{ margin: 0 }}>Fabs search</h2>
            {fabs.length > 0 && <DataStatusBadge status={fabsStatus} testId="fabs-data-status" />}
          </div>
          <div className="ws-form">
            <input className="ws-input" value={fabCity} onChange={(e) => setFabCity(e.target.value)} placeholder="city e.g. Pune" />
            <input className="ws-input" value={fabState} onChange={(e) => setFabState(e.target.value)} placeholder="state" />
            <input className="ws-input" value={originLat} onChange={(e) => setOriginLat(e.target.value)} placeholder="origin lat" />
            <input className="ws-input" value={originLng} onChange={(e) => setOriginLng(e.target.value)} placeholder="origin lng" />
            <input className="ws-input" value={distanceKm} onChange={(e) => setDistanceKm(e.target.value)} placeholder="distance km" />
            <input className="ws-input" value={requiredLayers} onChange={(e) => setRequiredLayers(e.target.value)} placeholder="required layers e.g. 6" />
            <input className="ws-input" value={minTrace} onChange={(e) => setMinTrace(e.target.value)} placeholder="min trace mm" />
            <button className="btn-generate" type="button" onClick={() => void searchFabs()} disabled={busy}>SEARCH FABS</button>
          </div>
          <div style={{ overflowX: 'auto' }}>
            <table>
              <thead><tr>{['name','city','state','layers','min_trace_mm','capabilities','distance_km'].map((c) => <th key={c}>{c}</th>)}</tr></thead>
              <tbody>{shownFabs.map((fab) => (
                <tr key={fab.id}>
                  <td>{fab.name}</td><td>{fab.city}</td><td>{fab.state ?? ''}</td>
                  <td>{fab.layers ?? 'unknown'}</td><td>{fab.min_trace_mm ?? 'unknown'}</td>
                  <td>{(fab.capabilities ?? []).join(', ')}</td><td>{fab.distance_km ?? ''}</td>
                </tr>
              ))}</tbody>
            </table>
          </div>
        </section>
      </div>
    </main>
  );
}
