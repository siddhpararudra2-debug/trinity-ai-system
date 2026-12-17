import type { ArtifactOut, RunStepResult } from '@/lib/api/trinity';

export function humanizeRunValue(value: string): string {
  return value.replaceAll('_', ' ').replace(/\b\w/g, (letter) => letter.toUpperCase());
}

export function artifactFilename(artifact: ArtifactOut): string {
  const name = artifact.path.split(/[\\/]/).pop();
  return name || `${artifact.type || 'file'}.${artifact.type || 'bin'}`;
}

function formatNumber(value: number): string {
  if (Number.isInteger(value)) return String(value);
  return String(Number(value.toFixed(6)));
}

/** One-line summary built only from fields the engine actually returned. */
export function runStepSummary(step: RunStepResult): string {
  const result = step.result ?? {};
  const engine = step.engine;

  if (engine === 'cad') {
    const type = typeof result.type === 'string' ? humanizeRunValue(result.type) : 'CAD part';
    const bits = [type];
    if (typeof result.triangle_count === 'number') {
      bits.push(`${result.triangle_count} triangles`);
    }
    return bits.join(' · ');
  }

  if (engine === 'pcb' && typeof result.component_count === 'number') {
    return `PCB with ${result.component_count} component${result.component_count === 1 ? '' : 's'}`;
  }

  if (engine === 'firmware') {
    const bits: string[] = [];
    if (typeof result.mcu === 'string' && result.mcu) bits.push(`MCU ${result.mcu}`);
    if (typeof result.project_id === 'string' && result.project_id) bits.push(`project ${result.project_id}`);
    if (typeof result.status === 'string' && result.status) bits.push(result.status);
    if (typeof result.source_lines === 'number') bits.push(`${result.source_lines} source lines`);
    if (bits.length) return bits.join(' · ');
  }

  if (engine === 'math') {
    const expression = typeof result.expression === 'string' ? result.expression : '';
    const solvedFor = typeof result.solved_for === 'string' && result.solved_for ? `${result.solved_for} = ` : '';
    const raw = result.result;
    const values = (Array.isArray(raw) ? raw : raw === undefined || raw === null ? [] : [raw])
      .map((item) => (typeof item === 'number' ? formatNumber(item) : String(item)));
    const answer = values.length ? `${solvedFor}${values.join(', ')}` : '';
    return [answer, expression].filter(Boolean).join(' · ');
  }

  if (engine === 'research') {
    if (typeof result.hit_count === 'number') {
      const docs = typeof result.total_documents === 'number' ? ` from ${result.total_documents} documents` : '';
      return `${result.hit_count} hit${result.hit_count === 1 ? '' : 's'}${docs}`;
    }
  }

  if (engine === 'verification') {
    const bits: string[] = [];
    if (typeof result.verified_count === 'number' && typeof result.total_components === 'number') {
      bits.push(`${result.verified_count}/${result.total_components} verified`);
    }
    const unverified = Array.isArray(result.unverified) ? result.unverified : [];
    if (unverified.length) {
      const refs = unverified
        .map((item) => {
          if (!item || typeof item !== 'object') return String(item);
          const record = item as Record<string, unknown>;
          return [record.ref, record.part_type].filter((part) => typeof part === 'string' && part).join(' ');
        })
        .filter(Boolean);
      if (refs.length) bits.push(`unverified: ${refs.join(', ')}`);
    }
    if (bits.length) return bits.join(' · ');
  }

  if (engine === 'literature') {
    const bits: string[] = [];
    if (typeof result.answer === 'string' && result.answer) bits.push(result.answer);
    if (typeof result.fallback_label === 'string' && result.fallback_label) bits.push(`(${result.fallback_label})`);
    if (bits.length) return bits.join(' ');
  }

  for (const key of ['summary', 'message', 'answer', 'report'] as const) {
    const value = result[key];
    if (typeof value === 'string' && value.trim()) return value.trim();
  }
  if (typeof result.verified === 'boolean') return result.verified ? 'verified' : 'not verified';
  if (typeof result.status === 'string' && result.status) return result.status;
  return '';
}

/** Render one docs[] entry from the /run response without inventing data. */
export function runDocSummary(doc: Record<string, unknown>): string {
  const kind = typeof doc.kind === 'string' ? doc.kind : '';
  if (kind === 'research_hit') {
    const bits: string[] = [];
    if (typeof doc.title === 'string' && doc.title) bits.push(doc.title);
    else if (typeof doc.doc_id === 'string') bits.push(doc.doc_id);
    if (typeof doc.score === 'number') bits.push(`score ${formatNumber(doc.score)}`);
    if (typeof doc.snippet === 'string' && doc.snippet) bits.push(doc.snippet);
    return bits.join(' · ');
  }
  if (kind === 'literature_answer') {
    return typeof doc.text === 'string' ? doc.text : typeof doc.answer === 'string' ? doc.answer : '';
  }
  if (kind === 'literature_source') {
    const bits: string[] = [];
    if (typeof doc.source === 'string') bits.push(doc.source);
    if (doc.page !== undefined && doc.page !== null) bits.push(`page ${String(doc.page)}`);
    return bits.join(' · ');
  }
  if (kind === 'document_parse') {
    const bits: string[] = [];
    if (typeof doc.path === 'string') bits.push(doc.path);
    if (typeof doc.format === 'string') bits.push(doc.format);
    if (typeof doc.page_count === 'number') bits.push(`${doc.page_count} pages`);
    if (typeof doc.text === 'string' && doc.text) bits.push(doc.text.slice(0, 160));
    return bits.join(' · ');
  }
  try {
    return JSON.stringify(doc).slice(0, 240);
  } catch {
    return String(doc);
  }
}
