"use strict";
(() => {
    const getElement = (selector) => {
        const element = document.querySelector(selector);
        if (!element)
            throw new Error(`Required chatbot element not found: ${selector}`);
        return element;
    };
    const getById = (id) => {
        const element = document.getElementById(id);
        if (!element)
            throw new Error(`Required chatbot element not found: #${id}`);
        return element;
    };
    // One place for the backend origin. Relative means same-origin (the
    // FastAPI server serves both this UI and /api). A deploy can override it
    // by setting window.__TRINITY_API_BASE__ before this module runs.
    const API_BASE = (window.__TRINITY_API_BASE__ || '/api').replace(/\/+$/, '');
    const RUN_TIMEOUT_MS = 180000;
    const REQUEST_TIMEOUT_MS = 30000;
    const UPLOAD_TIMEOUT_MS = 60000;
    const JSON_HEADERS = { 'Content-Type': 'application/json' };
    class TimeoutError extends Error {
    }
    class ApiError extends Error {
        constructor(code, message, details = null, status = 0) {
            super(message);
            this.name = 'ApiError';
            this.code = code;
            this.details = details;
            this.status = status;
        }
    }
    const apiUrl = (path) => `${API_BASE}${path.startsWith('/') ? path : `/${path}`}`;
    const hasDetails = (details) => {
        if (details === null || details === undefined)
            return false;
        if (typeof details === 'string')
            return details.trim().length > 0;
        if (Array.isArray(details))
            return details.length > 0;
        if (typeof details === 'object')
            return Object.keys(details).length > 0;
        return true;
    };
    const formatDetails = (details) => {
        if (typeof details === 'string')
            return details;
        try {
            return JSON.stringify(details, null, 2);
        }
        catch {
            return String(details);
        }
    };
    const errorFromPayload = (payload, fallbackCode, status = 0) => {
        if (payload && typeof payload === 'object') {
            const record = payload;
            const errors = record.errors;
            if (Array.isArray(errors) && errors.length) {
                const first = errors[0];
                if (first && typeof first === 'object') {
                    return new ApiError(String(first.code || fallbackCode), String(first.message || 'The request failed.'), first.details ?? null, status);
                }
            }
            const nested = record.message;
            if (nested && typeof nested === 'object') {
                const message = nested;
                return new ApiError(String(message.code || fallbackCode), String(message.message || 'The request failed.'), message.details ?? null, status);
            }
            if (typeof nested === 'string' && nested.trim()) {
                return new ApiError(String(record.code || fallbackCode), nested, record.details ?? null, status);
            }
            const detail = record.detail;
            if (typeof detail === 'string' && detail.trim()) {
                return new ApiError(fallbackCode, detail, null, status);
            }
            if (Array.isArray(detail) && detail.length) {
                const parts = detail.map((item) => {
                    if (item && typeof item === 'object' && 'msg' in item) {
                        return String(item.msg ?? '');
                    }
                    return String(item);
                });
                return new ApiError('validation_error', parts.filter(Boolean).join('; ') || `Request failed (HTTP ${status}).`, detail, status);
            }
        }
        return new ApiError(fallbackCode, `Trinity returned an error (HTTP ${status}).`, null, status);
    };
    const toBubbleError = (error) => {
        if (error instanceof ApiError) {
            return {
                code: error.code,
                message: error.message,
                ...(hasDetails(error.details) ? { details: error.details } : {})
            };
        }
        if (error instanceof TimeoutError) {
            return { code: 'timeout', message: 'Trinity took too long to respond. Please try again.' };
        }
        return { code: 'network_error', message: "Couldn't reach Trinity. Check your connection and try again." };
    };
    const readBody = async (response) => {
        const text = await response.text();
        if (!text)
            return null;
        try {
            return JSON.parse(text);
        }
        catch {
            return null;
        }
    };
    const fetchWithTimeout = async (url, init, timeoutMs) => {
        const controller = new AbortController();
        let timedOut = false;
        const timer = window.setTimeout(() => {
            timedOut = true;
            controller.abort();
        }, timeoutMs);
        try {
            return await fetch(url, { ...init, signal: controller.signal });
        }
        catch (error) {
            if (timedOut)
                throw new TimeoutError('timeout');
            throw error;
        }
        finally {
            window.clearTimeout(timer);
        }
    };
    const requestJson = async (path, init = {}, timeoutMs = REQUEST_TIMEOUT_MS) => {
        const response = await fetchWithTimeout(apiUrl(path), init, timeoutMs);
        const payload = await readBody(response);
        if (!response.ok)
            throw errorFromPayload(payload, 'request_failed', response.status);
        return payload;
    };
    const humanizeRunValue = (value) => value.replace(/_/g, ' ').replace(/\b\w/g, (letter) => letter.toUpperCase());
    const formatRunNumber = (value) => {
        if (Number.isInteger(value))
            return String(value);
        return String(Number(value.toFixed(6)));
    };
    const artifactFilename = (artifact) => {
        const name = artifact.path ? artifact.path.split(/[\\/]/).pop() || '' : '';
        return name || `${artifact.type || 'file'}.${artifact.type || 'bin'}`;
    };
    const runStepSummary = (step) => {
        const result = step.result || {};
        const engine = step.engine || '';
        if (engine === 'cad') {
            const type = typeof result.type === 'string' ? humanizeRunValue(result.type) : 'CAD part';
            const bits = [type];
            if (typeof result.triangle_count === 'number')
                bits.push(`${result.triangle_count} triangles`);
            return bits.join(' · ');
        }
        if (engine === 'pcb' && typeof result.component_count === 'number') {
            return `PCB with ${result.component_count} component${result.component_count === 1 ? '' : 's'}`;
        }
        if (engine === 'firmware') {
            const bits = [];
            if (typeof result.mcu === 'string' && result.mcu)
                bits.push(`MCU ${result.mcu}`);
            if (typeof result.project_id === 'string' && result.project_id)
                bits.push(`project ${result.project_id}`);
            if (typeof result.status === 'string' && result.status)
                bits.push(result.status);
            if (typeof result.source_lines === 'number')
                bits.push(`${result.source_lines} source lines`);
            if (bits.length)
                return bits.join(' · ');
        }
        if (engine === 'math') {
            const raw = result.result;
            const values = (Array.isArray(raw) ? raw : raw === undefined || raw === null ? [] : [raw])
                .map((item) => (typeof item === 'number' ? formatRunNumber(item) : String(item)));
            const solvedFor = typeof result.solved_for === 'string' && result.solved_for ? `${result.solved_for} = ` : '';
            const answer = values.length ? `${solvedFor}${values.join(', ')}` : '';
            return [answer, typeof result.expression === 'string' ? result.expression : ''].filter(Boolean).join(' · ');
        }
        if (engine === 'research' && typeof result.hit_count === 'number') {
            const docs = typeof result.total_documents === 'number' ? ` from ${result.total_documents} documents` : '';
            return `${result.hit_count} hit${result.hit_count === 1 ? '' : 's'}${docs}`;
        }
        if (engine === 'verification') {
            const bits = [];
            if (typeof result.verified_count === 'number' && typeof result.total_components === 'number') {
                bits.push(`${result.verified_count}/${result.total_components} verified`);
            }
            const unverified = Array.isArray(result.unverified) ? result.unverified : [];
            if (unverified.length) {
                const refs = unverified
                    .map((item) => {
                    if (!item || typeof item !== 'object')
                        return String(item);
                    const record = item;
                    return [record.ref, record.part_type].filter((part) => typeof part === 'string' && part).join(' ');
                })
                    .filter(Boolean);
                if (refs.length)
                    bits.push(`unverified: ${refs.join(', ')}`);
            }
            if (bits.length)
                return bits.join(' · ');
        }
        if (engine === 'crosscheck') {
            const bits = [];
            if (typeof result.status === 'string' && result.status)
                bits.push(humanizeRunValue(result.status));
            if (typeof result.overall_status === 'string' && result.overall_status)
                bits.push(result.overall_status);
            const before = result.before;
            const after = result.after;
            if (before && typeof before === 'object' && after && typeof after === 'object') {
                const beforeStatus = before.overall_status;
                const afterStatus = after.overall_status;
                if (typeof beforeStatus === 'string' && typeof afterStatus === 'string') {
                    bits.push(`${beforeStatus} -> ${afterStatus}`);
                }
            }
            if (Array.isArray(result.checks)) {
                bits.push(`${result.checks.length} failing check${result.checks.length === 1 ? '' : 's'}`);
            }
            if (Array.isArray(result.patches)) {
                bits.push(`${result.patches.length} patch${result.patches.length === 1 ? '' : 'es'}`);
            }
            if (Array.isArray(result.needs_manual_change) && result.needs_manual_change.length) {
                bits.push(`${result.needs_manual_change.length} needs manual change`);
            }
            if (bits.length)
                return bits.join(' · ');
        }
        if (engine === 'literature') {
            const bits = [];
            if (typeof result.answer === 'string' && result.answer)
                bits.push(result.answer);
            if (typeof result.fallback_label === 'string' && result.fallback_label)
                bits.push(`(${result.fallback_label})`);
            if (bits.length)
                return bits.join(' ');
        }
        for (const key of ['summary', 'message', 'answer', 'report']) {
            const value = result[key];
            if (typeof value === 'string' && value.trim())
                return value.trim();
        }
        if (typeof result.verified === 'boolean')
            return result.verified ? 'verified' : 'not verified';
        if (typeof result.status === 'string' && result.status)
            return result.status;
        return '';
    };
    const runDocSummary = (doc) => {
        if (doc.kind === 'research_hit') {
            const bits = [];
            if (typeof doc.title === 'string' && doc.title)
                bits.push(doc.title);
            else if (typeof doc.doc_id === 'string')
                bits.push(doc.doc_id);
            if (typeof doc.score === 'number')
                bits.push(`score ${formatRunNumber(doc.score)}`);
            if (typeof doc.snippet === 'string' && doc.snippet)
                bits.push(doc.snippet);
            return bits.join(' · ');
        }
        if (doc.kind === 'literature_answer') {
            return typeof doc.text === 'string' ? doc.text : typeof doc.answer === 'string' ? doc.answer : '';
        }
        if (doc.kind === 'literature_source') {
            const bits = [];
            if (typeof doc.source === 'string')
                bits.push(doc.source);
            if (doc.page !== undefined && doc.page !== null)
                bits.push(`page ${String(doc.page)}`);
            return bits.join(' · ');
        }
        if (doc.kind === 'document_parse') {
            const bits = [];
            if (typeof doc.path === 'string')
                bits.push(doc.path);
            if (typeof doc.format === 'string')
                bits.push(doc.format);
            if (typeof doc.page_count === 'number')
                bits.push(`${doc.page_count} pages`);
            if (typeof doc.text === 'string' && doc.text)
                bits.push(doc.text.slice(0, 160));
            return bits.join(' · ');
        }
        try {
            return JSON.stringify(doc).slice(0, 240);
        }
        catch {
            return '';
        }
    };
    const resolveDataStatus = async (run) => {
        const steps = run.steps || [];
        for (const step of steps) {
            const direct = step.result?.data_status;
            if (typeof direct === 'string' && direct)
                return direct;
        }
        // The parts/fabs catalogs are the verified-data source. Any run that
        // touches pcb/firmware/parts quotes those catalogs, so read their status
        // header/rows rather than guessing a badge.
        const engines = new Set([run.engine || '', ...steps.map((step) => step.engine || '')]);
        if (!['pcb', 'firmware', 'parts'].some((engine) => engines.has(engine)))
            return null;
        try {
            const response = await fetchWithTimeout(apiUrl('/parts'), { method: 'GET' }, 15000);
            if (!response.ok)
                return null;
            const header = response.headers.get('X-Data-Status');
            if (header)
                return header;
            const rows = (await readBody(response));
            return Array.isArray(rows) && rows.length ? String(rows[0].data_status || '') || null : null;
        }
        catch {
            return null;
        }
    };
    const primaryValidation = (run) => {
        for (const step of run.steps || []) {
            if (step.validation?.status)
                return step.validation;
        }
        return null;
    };
    const runContent = (run) => {
        const steps = run.steps || [];
        if (!steps.length)
            return run.answer || 'The run returned no steps.';
        return steps.map((step) => {
            const summary = runStepSummary(step);
            if (step.status === 'completed')
                return summary ? `${step.id}: ${summary}` : `${step.id}: completed`;
            if (step.status === 'failed') {
                const failure = step.errors?.[0]?.message;
                return `${step.id} (failed): ${summary || failure || 'step failed'}`;
            }
            return `${step.id} (${step.status}): ${summary || 'blocked by an upstream failure'}`;
        }).join('\n');
    };
    const generateReply = async (text, options) => {
        const body = { prompt: text, mode: options.mode || 'inspect' };
        if (options.engine)
            body.engine = options.engine;
        if (options.recordId)
            body.record_id = options.recordId;
        if (options.confirm)
            body.confirm = true;
        if (options.attachmentIds?.length)
            body.attachment_ids = options.attachmentIds;
        const run = await requestJson('/run', { method: 'POST', headers: JSON_HEADERS, body: JSON.stringify(body) }, RUN_TIMEOUT_MS);
        if (!run || typeof run !== 'object' || !Array.isArray(run.steps)) {
            throw new ApiError('invalid_response', 'Trinity returned an invalid run response.');
        }
        const normalized = {
            ...run,
            steps: (run.steps || []).map((step) => ({
                ...step,
                depends_on: Array.isArray(step.depends_on) ? step.depends_on : [],
                parameters: step.parameters && typeof step.parameters === 'object' ? step.parameters : {},
                result: step.result && typeof step.result === 'object' ? step.result : {},
                artifacts: Array.isArray(step.artifacts) ? step.artifacts : [],
                validation: step.validation ?? null,
                errors: Array.isArray(step.errors) ? step.errors : [],
                job_id: typeof step.job_id === 'string' ? step.job_id : ''
            })),
            files: Array.isArray(run.files) ? run.files.filter((file) => Boolean(file?.artifact_id)) : [],
            docs: Array.isArray(run.docs) ? run.docs : [],
            calculations: run.calculations && typeof run.calculations === 'object' ? run.calculations : {},
            errors: Array.isArray(run.errors) ? run.errors : []
        };
        const dataStatus = await resolveDataStatus(normalized);
        return {
            content: runContent(normalized),
            artifacts: normalized.files || [],
            validation: primaryValidation(normalized),
            dataStatus,
            run: normalized
        };
    };
    const uploadAttachment = (file) => {
        const body = new FormData();
        body.append('file', file);
        return requestJson('/uploads/attachments', { method: 'POST', body }, UPLOAD_TIMEOUT_MS);
    };
    const uploadAll = async (files) => {
        const uploaded = [];
        for (const file of files)
            uploaded.push(await uploadAttachment(file));
        return uploaded;
    };
    const video = getById('hero-motion');
    const quote = getElement('.quote-line');
    const input = getElement('.message');
    const messagesNode = getById('messages');
    const conversation = getElement('.conversation');
    const form = getElement('.chat-dock');
    const modeSelect = getById('run-mode');
    const engineSelect = getById('run-engine');
    const recordIdInput = getById('run-record-id');
    const confirmInput = getById('run-confirm');
    const historyPanel = getById('history-panel');
    const settingsPanel = getById('settings-panel');
    const scrim = getById('panel-scrim');
    const historyList = getById('history-list');
    const historySearch = getById('history-search');
    const nameSetting = getById('name-setting');
    const fileInput = getById('file-input');
    const attachmentList = getById('attachment-list');
    const attachButton = getById('attach-trigger');
    const mascotMotion = getById('mascot-motion');
    let pendingReplies = 0;
    const quotes = [
        'Ready when you are.',
        'The world needs your inputs to function. You can’t quit now.',
        'Your next idea might change everything.',
        'One small step can change the whole day.',
        'Take a breath. Then make something brilliant.',
        'You’ve got this. The future is rooting for you.'
    ];
    const CHAT_STORAGE_KEY = 'trinty-chats';
    const ACTIVE_STORAGE_KEY = 'trinty-active-chat';
    let name = '';
    let activeChatId = '';
    let chats = [];
    let selectedFiles = [];
    try {
        name = localStorage.getItem('trinty-name') || '';
        chats = JSON.parse(localStorage.getItem(CHAT_STORAGE_KEY) || '[]');
        activeChatId = localStorage.getItem(ACTIVE_STORAGE_KEY) || '';
        if (!Array.isArray(chats))
            chats = [];
    }
    catch {
        chats = [];
        activeChatId = '';
    }
    const activeChat = () => chats.find((chat) => chat.id === activeChatId);
    const safeSave = () => {
        try {
            localStorage.setItem(CHAT_STORAGE_KEY, JSON.stringify(chats));
            if (activeChatId)
                localStorage.setItem(ACTIVE_STORAGE_KEY, activeChatId);
            else
                localStorage.removeItem(ACTIVE_STORAGE_KEY);
        }
        catch {
            // The interface remains usable when storage is unavailable or full.
        }
    };
    const scrollToLatest = () => {
        conversation.scrollTop = conversation.scrollHeight;
    };
    const formatBytes = (size) => {
        if (typeof size !== 'number' || !Number.isFinite(size) || size < 0)
            return '';
        const units = ['B', 'KB', 'MB', 'GB'];
        let value = size;
        let index = 0;
        while (value >= 1024 && index < units.length - 1) {
            value /= 1024;
            index += 1;
        }
        return `${index === 0 || value >= 10 ? value.toFixed(0) : value.toFixed(1)} ${units[index]}`;
    };
    const appendRunBlock = (parent, run) => {
        const block = document.createElement('div');
        block.className = 'run-result';
        block.dataset.testid = 'run-result';
        block.dataset.runSuccess = String(Boolean(run.success));
        block.dataset.runTemplate = run.template || '';
        const meta = document.createElement('div');
        meta.className = 'run-meta';
        const statusChip = document.createElement('span');
        statusChip.className = `result-chip${run.success ? ' is-ok' : ' is-fail'}`;
        statusChip.textContent = run.success ? 'SUCCESS' : 'COMPLETED WITH FAILURES';
        statusChip.dataset.runStatus = run.success ? 'success' : 'completed_with_failures';
        meta.appendChild(statusChip);
        const route = document.createElement('span');
        route.className = 'run-route';
        route.textContent = `${run.engine || ''}.${run.operation || ''} · ${run.template || ''} · ${run.mode || ''}`;
        meta.appendChild(route);
        block.appendChild(meta);
        const answer = document.createElement('p');
        answer.className = 'run-answer';
        answer.dataset.testid = 'run-answer';
        answer.textContent = run.answer || '';
        block.appendChild(answer);
        const steps = run.steps || [];
        if (steps.length) {
            const list = document.createElement('ol');
            list.className = 'run-steps';
            list.setAttribute('aria-label', 'Run steps');
            steps.forEach((step) => {
                const item = document.createElement('li');
                item.className = 'run-step';
                item.dataset.testid = `run-step-${step.id}`;
                item.dataset.stepId = step.id;
                item.dataset.stepStatus = step.status || '';
                item.dataset.engine = step.engine || '';
                const head = document.createElement('div');
                head.className = 'run-step-head';
                const name = document.createElement('strong');
                name.textContent = step.id || 'step';
                const engine = document.createElement('span');
                engine.className = 'step-engine';
                engine.textContent = `${step.engine || ''}.${step.operation || ''}`;
                const status = document.createElement('span');
                status.className = `step-status${step.status === 'completed' ? ' is-ok' : step.status === 'failed' ? ' is-fail' : ''}`;
                status.textContent = step.status || 'unknown';
                head.append(name, engine, status);
                if (step.validation?.status) {
                    const validation = document.createElement('span');
                    validation.className = 'step-validation';
                    validation.textContent = step.validation.status;
                    head.appendChild(validation);
                }
                item.appendChild(head);
                const summary = runStepSummary(step);
                if (summary) {
                    const summaryLine = document.createElement('p');
                    summaryLine.className = 'run-step-summary';
                    summaryLine.textContent = summary;
                    item.appendChild(summaryLine);
                }
                const deps = step.depends_on || [];
                if (deps.length) {
                    const depsLine = document.createElement('p');
                    depsLine.className = 'run-step-deps';
                    depsLine.textContent = `depends on: ${deps.join(', ')}`;
                    item.appendChild(depsLine);
                }
                const stepErrors = step.errors || [];
                if (stepErrors.length) {
                    const errorsList = document.createElement('ul');
                    errorsList.className = 'step-errors';
                    stepErrors.forEach((error) => {
                        const li = document.createElement('li');
                        const code = document.createElement('span');
                        code.className = 'error-code';
                        code.textContent = error.code || 'step_error';
                        li.append(code, document.createTextNode(` ${error.message || ''}`));
                        errorsList.appendChild(li);
                    });
                    item.appendChild(errorsList);
                }
                const details = document.createElement('details');
                details.className = 'run-step-details';
                const summaryEl = document.createElement('summary');
                summaryEl.textContent = 'parameters & result';
                const pre = document.createElement('pre');
                pre.textContent = formatDetails({
                    job_id: step.job_id || '',
                    parameters: step.parameters || {},
                    result: step.result || {},
                    validation: step.validation ?? null
                });
                details.append(summaryEl, pre);
                item.appendChild(details);
                list.appendChild(item);
            });
            block.appendChild(list);
        }
        const files = (run.files || []).filter((file) => Boolean(file?.artifact_id));
        if (files.length) {
            const section = document.createElement('div');
            section.className = 'run-files';
            const label = document.createElement('span');
            label.className = 'run-section-label';
            label.textContent = 'FILES';
            const links = document.createElement('div');
            links.className = 'artifact-links';
            files.forEach((file) => {
                const link = document.createElement('a');
                link.className = 'artifact-link';
                link.dataset.artifactType = file.type || '';
                link.href = apiUrl(`/artifacts/${encodeURIComponent(file.artifact_id)}`);
                const filename = artifactFilename(file);
                link.download = filename;
                link.title = file.path || '';
                link.textContent = `${(file.type || 'file').toUpperCase()} · ${filename}`;
                links.appendChild(link);
            });
            section.append(label, links);
            block.appendChild(section);
        }
        const docs = run.docs || [];
        if (docs.length) {
            const section = document.createElement('div');
            section.className = 'run-docs';
            const label = document.createElement('span');
            label.className = 'run-section-label';
            label.textContent = 'DOCUMENTS';
            const list = document.createElement('ul');
            docs.forEach((doc) => {
                const li = document.createElement('li');
                li.dataset.docKind = doc.kind || '';
                const kind = document.createElement('strong');
                kind.textContent = doc.kind || 'doc';
                const summary = runDocSummary(doc);
                li.append(kind, document.createTextNode(summary ? ` ${summary}` : ''));
                list.appendChild(li);
            });
            section.append(label, list);
            block.appendChild(section);
        }
        const runErrors = run.errors || [];
        if (runErrors.length) {
            const section = document.createElement('div');
            section.className = 'run-errors';
            section.dataset.runErrors = 'true';
            const label = document.createElement('span');
            label.className = 'run-section-label';
            label.textContent = 'ERRORS';
            const list = document.createElement('ul');
            runErrors.forEach((error) => {
                const li = document.createElement('li');
                const code = document.createElement('span');
                code.className = 'error-code';
                code.textContent = error.code || 'run_error';
                const prefix = error.step_id ? `${error.step_id}: ` : '';
                li.append(code, document.createTextNode(` ${prefix}${error.message || ''}`));
                list.appendChild(li);
            });
            section.append(label, list);
            block.appendChild(section);
        }
        const calculations = run.calculations || {};
        const calculationKeys = Object.keys(calculations);
        if (calculationKeys.length) {
            const details = document.createElement('details');
            details.className = 'run-step-details run-calculations';
            const summaryEl = document.createElement('summary');
            summaryEl.textContent = `calculations (${calculationKeys.length})`;
            const pre = document.createElement('pre');
            pre.textContent = formatDetails(calculations);
            details.append(summaryEl, pre);
            block.appendChild(details);
        }
        parent.appendChild(block);
    };
    const renderResultBlock = (bubble, message) => {
        const block = document.createElement('div');
        block.className = 'result-block';
        if (message.error) {
            const code = document.createElement('span');
            code.className = 'error-code';
            code.textContent = message.error.code;
            block.appendChild(code);
            if (hasDetails(message.error.details)) {
                const details = document.createElement('div');
                details.className = 'error-details';
                const text = formatDetails(message.error.details);
                details.textContent = text.length > 2000 ? `${text.slice(0, 2000)}…` : text;
                block.appendChild(details);
            }
        }
        const meta = document.createElement('div');
        meta.className = 'result-meta';
        const validationStatus = message.validation?.status;
        if (validationStatus) {
            const chip = document.createElement('span');
            chip.className = `result-chip${validationStatus === 'FAILED' ? ' is-fail' : validationStatus === 'VERIFIED' || validationStatus === 'VALIDATED' ? ' is-ok' : ''}`;
            chip.textContent = validationStatus;
            chip.dataset.validationStatus = validationStatus;
            const checks = message.validation?.checks;
            if (checks && Object.keys(checks).length)
                chip.title = formatDetails(checks);
            meta.appendChild(chip);
        }
        if (message.dataStatus && message.dataStatus !== 'VERIFIED') {
            const badge = document.createElement('span');
            badge.className = 'data-badge';
            badge.textContent = 'Unverified data';
            badge.dataset.dataStatus = message.dataStatus;
            badge.title = `Catalog data status: ${message.dataStatus}`;
            meta.appendChild(badge);
        }
        if (meta.childElementCount)
            block.appendChild(meta);
        if (message.run) {
            appendRunBlock(block, message.run);
        }
        else {
            const artifacts = (message.artifacts || []).filter((artifact) => Boolean(artifact?.artifact_id));
            if (artifacts.length) {
                const links = document.createElement('div');
                links.className = 'artifact-links';
                artifacts.forEach((artifact) => {
                    const link = document.createElement('a');
                    link.className = 'artifact-link';
                    link.href = apiUrl(`/artifacts/${encodeURIComponent(artifact.artifact_id)}`);
                    link.dataset.artifactType = artifact.type || '';
                    const filename = artifact.path ? artifact.path.split(/[\\/]/).pop() || '' : '';
                    link.textContent = filename || `${(artifact.type || 'file').toUpperCase()} download`;
                    if (filename)
                        link.download = filename;
                    const metaText = [artifact.type, artifact.size_bytes ? formatBytes(artifact.size_bytes) : ''].filter(Boolean).join(' · ');
                    if (metaText)
                        link.title = metaText;
                    links.appendChild(link);
                });
                block.appendChild(links);
            }
        }
        if (block.childElementCount)
            bubble.appendChild(block);
    };
    const appendMessage = (message, typing = false) => {
        const row = document.createElement('div');
        row.className = `message-row ${message.role}${typing ? ' typing' : ''}`;
        if (message.error)
            row.dataset.error = 'true';
        const bubble = document.createElement('div');
        bubble.className = 'bubble';
        bubble.textContent = message.content;
        if (message.attachments?.length) {
            const attachmentGroup = document.createElement('div');
            attachmentGroup.className = 'message-attachments';
            message.attachments.forEach((fileName) => {
                const item = document.createElement('span');
                item.className = 'message-attachment';
                item.textContent = fileName;
                attachmentGroup.appendChild(item);
            });
            bubble.appendChild(attachmentGroup);
        }
        renderResultBlock(bubble, message);
        row.appendChild(bubble);
        messagesNode.appendChild(row);
        return row;
    };
    const renderMessages = (items, typing = false) => {
        messagesNode.replaceChildren();
        items.forEach((message) => appendMessage(message));
        if (typing)
            appendMessage({ role: 'assistant', content: 'Thinking…' }, true);
        requestAnimationFrame(scrollToLatest);
    };
    const renderAttachmentQueue = () => {
        attachmentList.replaceChildren();
        selectedFiles.forEach((file, index) => {
            const chip = document.createElement('div');
            chip.className = 'attachment-chip';
            const fileName = document.createElement('span');
            fileName.className = 'attachment-name';
            fileName.textContent = file.name;
            const remove = document.createElement('button');
            remove.type = 'button';
            remove.className = 'attachment-remove';
            remove.dataset.removeAttachment = String(index);
            remove.setAttribute('aria-label', `Remove ${file.name}`);
            remove.textContent = '×';
            chip.append(fileName, remove);
            attachmentList.appendChild(chip);
        });
    };
    const homeGreeting = () => name ? `Good morning, ${name}.` : 'Ready when you are.';
    const renderHome = () => {
        activeChatId = '';
        document.body.classList.remove('chat-active');
        safeSave();
        messagesNode.replaceChildren();
        quote.textContent = homeGreeting();
        input.value = '';
        selectedFiles = [];
        fileInput.value = '';
        renderAttachmentQueue();
        renderHistory();
    };
    const renderHistory = () => {
        const query = historySearch.value.trim().toLowerCase();
        const visibleChats = [...chats]
            .sort((a, b) => b.updatedAt - a.updatedAt)
            .filter((chat) => !query || chat.title.toLowerCase().includes(query) || chat.messages.some((message) => message.content.toLowerCase().includes(query)));
        historyList.replaceChildren();
        if (!visibleChats.length) {
            const empty = document.createElement('p');
            empty.className = 'history-empty';
            empty.textContent = query ? 'No chats match your search.' : 'Your conversations will show up here.';
            historyList.appendChild(empty);
            return;
        }
        visibleChats.forEach((chat) => {
            const row = document.createElement('div');
            row.className = `history-item${chat.id === activeChatId ? ' is-current' : ''}`;
            const openButton = document.createElement('button');
            openButton.className = 'history-open-item';
            openButton.type = 'button';
            openButton.dataset.chatId = chat.id;
            openButton.textContent = chat.title;
            const deleteButton = document.createElement('button');
            deleteButton.className = 'history-delete';
            deleteButton.type = 'button';
            deleteButton.dataset.deleteChat = chat.id;
            deleteButton.setAttribute('aria-label', `Delete ${chat.title}`);
            deleteButton.textContent = '×';
            row.append(openButton, deleteButton);
            historyList.appendChild(row);
        });
    };
    const closePanels = () => {
        historyPanel.classList.remove('is-open');
        settingsPanel.classList.remove('is-open');
        historyPanel.setAttribute('aria-hidden', 'true');
        settingsPanel.setAttribute('aria-hidden', 'true');
        scrim.hidden = true;
    };
    const openPanel = (panel) => {
        closePanels();
        panel.classList.add('is-open');
        panel.setAttribute('aria-hidden', 'false');
        scrim.hidden = false;
        if (panel === settingsPanel)
            nameSetting.value = name;
        if (panel === historyPanel)
            renderHistory();
    };
    const openChat = (chatId) => {
        const chat = chats.find((item) => item.id === chatId);
        if (!chat)
            return;
        activeChatId = chat.id;
        safeSave();
        document.body.classList.add('chat-active');
        renderMessages(chat.messages);
        renderHistory();
        closePanels();
        input.focus();
    };
    const newChat = () => {
        closePanels();
        renderHome();
        input.focus();
    };
    let quoteIndex = 0;
    const rotateQuote = () => {
        quote.classList.add('is-changing');
        window.setTimeout(() => {
            quoteIndex = (quoteIndex + 1) % (quotes.length + (name ? 1 : 0));
            quote.textContent = name && quoteIndex === quotes.length ? `Good morning, ${name}.` : quotes[quoteIndex];
            quote.classList.remove('is-changing');
        }, 560);
    };
    window.setInterval(rotateQuote, 4800);
    const keepPlaying = () => {
        if (document.visibilityState === 'visible' && video.paused)
            void video.play().catch(() => undefined);
    };
    video.addEventListener('canplay', keepPlaying);
    video.addEventListener('ended', () => {
        video.currentTime = 0;
        keepPlaying();
    });
    document.addEventListener('visibilitychange', keepPlaying);
    window.setInterval(() => {
        if (document.visibilityState === 'visible' && video.readyState >= 2)
            keepPlaying();
    }, 2500);
    void video.play().catch(() => undefined);
    const updateMascot = () => {
        mascotMotion.dataset.state = pendingReplies > 0 ? 'working' : 'idle';
    };
    const persistAssistant = (chatId, message) => {
        const current = chats.find((item) => item.id === chatId);
        if (!current)
            return;
        current.messages.push(message);
        current.updatedAt = Date.now();
        safeSave();
        if (activeChatId === chatId)
            renderMessages(current.messages);
        renderHistory();
    };
    const handlePrompt = async (chatId, entered, files, options) => {
        try {
            const uploaded = files.length ? await uploadAll(files) : [];
            if (!entered) {
                persistAssistant(chatId, {
                    role: 'assistant',
                    content: `Uploaded ${uploaded.length} file${uploaded.length === 1 ? '' : 's'}. Ask me what to build or analyze next.`,
                    ...(uploaded.length ? { artifacts: uploaded } : {})
                });
                return;
            }
            const reply = await generateReply(entered, {
                ...options,
                attachmentIds: uploaded.map((item) => item.artifact_id)
            });
            persistAssistant(chatId, {
                role: 'assistant',
                content: reply.content,
                ...(reply.artifacts.length ? { artifacts: reply.artifacts } : {}),
                ...(reply.validation ? { validation: reply.validation } : {}),
                ...(reply.dataStatus ? { dataStatus: reply.dataStatus } : {}),
                ...(reply.run ? { run: reply.run } : {}),
                ...(reply.error ? { error: reply.error } : {})
            });
        }
        catch (error) {
            const failure = toBubbleError(error);
            persistAssistant(chatId, { role: 'assistant', content: failure.message, error: failure });
        }
        finally {
            pendingReplies = Math.max(0, pendingReplies - 1);
            updateMascot();
        }
    };
    form.addEventListener('submit', (event) => {
        event.preventDefault();
        const entered = input.value.trim();
        const attachedFiles = [...selectedFiles];
        if (!entered && !attachedFiles.length)
            return;
        const messageText = entered || 'Please take a look at these files.';
        const attachmentNames = attachedFiles.map((file) => file.name);
        let chat = activeChat();
        if (!chat) {
            chat = { id: `${Date.now()}-${Math.random().toString(36).slice(2, 8)}`, title: (entered || attachmentNames[0] || 'New chat').slice(0, 48), updatedAt: Date.now(), messages: [] };
            chats.push(chat);
            activeChatId = chat.id;
        }
        document.body.classList.add('chat-active');
        pendingReplies += 1;
        updateMascot();
        chat.messages.push({ role: 'user', content: messageText, ...(attachmentNames.length ? { attachments: attachmentNames } : {}) });
        chat.updatedAt = Date.now();
        safeSave();
        renderMessages(chat.messages, true);
        renderHistory();
        const responseChatId = chat.id;
        const runOptions = {
            mode: modeSelect.value || 'inspect',
            engine: engineSelect.value || '',
            recordId: recordIdInput.value.trim(),
            confirm: confirmInput.checked
        };
        selectedFiles = [];
        fileInput.value = '';
        renderAttachmentQueue();
        input.value = '';
        input.focus();
        void handlePrompt(responseChatId, entered, attachedFiles, runOptions);
    });
    attachButton.addEventListener('click', () => fileInput.click());
    fileInput.addEventListener('change', () => {
        const incomingFiles = Array.from(fileInput.files || []);
        incomingFiles.forEach((file) => {
            const alreadySelected = selectedFiles.some((existing) => existing.name === file.name && existing.size === file.size && existing.lastModified === file.lastModified);
            if (!alreadySelected)
                selectedFiles.push(file);
        });
        fileInput.value = '';
        renderAttachmentQueue();
        if (selectedFiles.length)
            input.focus();
    });
    attachmentList.addEventListener('click', (event) => {
        const target = event.target;
        if (!(target instanceof HTMLElement))
            return;
        const removeButton = target.closest('[data-remove-attachment]');
        if (!removeButton)
            return;
        const index = Number(removeButton.dataset.removeAttachment);
        if (Number.isInteger(index))
            selectedFiles.splice(index, 1);
        renderAttachmentQueue();
    });
    getById('history-open').addEventListener('click', () => openPanel(historyPanel));
    getById('settings-open').addEventListener('click', () => openPanel(settingsPanel));
    getById('new-chat').addEventListener('click', newChat);
    getById('panel-new-chat').addEventListener('click', newChat);
    document.querySelectorAll('[data-close-panel]').forEach((button) => button.addEventListener('click', closePanels));
    scrim.addEventListener('click', closePanels);
    historySearch.addEventListener('input', renderHistory);
    historyList.addEventListener('click', (event) => {
        const target = event.target;
        if (!(target instanceof HTMLElement))
            return;
        const deleteButton = target.closest('[data-delete-chat]');
        if (deleteButton) {
            const chatId = deleteButton.dataset.deleteChat || '';
            const chat = chats.find((item) => item.id === chatId);
            if (!chat || !window.confirm(`Delete “${chat.title}”?`))
                return;
            chats = chats.filter((item) => item.id !== chatId);
            if (activeChatId === chatId)
                renderHome();
            safeSave();
            renderHistory();
            return;
        }
        const openButton = target.closest('[data-chat-id]');
        if (openButton?.dataset.chatId)
            openChat(openButton.dataset.chatId);
    });
    document.querySelectorAll('[data-prompt]').forEach((button) => {
        button.addEventListener('click', () => {
            input.value = button.dataset.prompt || '';
            form.requestSubmit();
        });
    });
    getById('save-name').addEventListener('click', () => {
        name = nameSetting.value.trim().replace(/[<>]/g, '').slice(0, 32);
        try {
            if (name)
                localStorage.setItem('trinty-name', name);
            else
                localStorage.removeItem('trinty-name');
        }
        catch { /* Keep the preference for this session. */ }
        quote.textContent = homeGreeting();
        closePanels();
    });
    getById('clear-history').addEventListener('click', () => {
        if (!chats.length || !window.confirm('Clear all saved chats on this device?'))
            return;
        chats = [];
        renderHome();
        renderHistory();
    });
    document.addEventListener('keydown', (event) => {
        if (event.key === 'Escape')
            closePanels();
        if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 'k') {
            event.preventDefault();
            openPanel(historyPanel);
            historySearch.focus();
        }
    });
    const savedChat = activeChat();
    if (savedChat) {
        document.body.classList.add('chat-active');
        renderMessages(savedChat.messages);
    }
    else {
        activeChatId = '';
        messagesNode.replaceChildren();
        quote.textContent = homeGreeting();
    }
    nameSetting.value = name;
    renderHistory();
    renderAttachmentQueue();
    const backendStatus = document.getElementById('backend-status');
    const refreshBackendStatus = async () => {
        if (!backendStatus)
            return;
        try {
            const response = await fetch(apiUrl('/health'), { cache: 'no-store' });
            const health = response.ok ? await readBody(response) : null;
            const native = health && typeof health.native === 'object' && health.native !== null
                ? health.native
                : {};
            if (health && health.status === 'ok') {
                backendStatus.dataset.state = 'online';
                backendStatus.textContent = `Backend online · ${String(native.state || 'NATIVE_UNKNOWN')}`;
                backendStatus.title = `${String(health.service || 'Trinity API')} ${String(health.version || '')}`.trim();
            }
            else {
                backendStatus.dataset.state = 'offline';
                backendStatus.textContent = 'Backend offline';
                backendStatus.title = `GET ${apiUrl('/health')} did not answer as healthy`;
            }
        }
        catch {
            backendStatus.dataset.state = 'offline';
            backendStatus.textContent = 'Backend offline';
            backendStatus.title = `GET ${apiUrl('/health')} did not answer`;
        }
    };
    void refreshBackendStatus();
    window.setInterval(() => { void refreshBackendStatus(); }, 30000);
    const loadRunEngines = async () => {
        try {
            const engines = await requestJson('/engines', { method: 'GET' });
            if (!Array.isArray(engines))
                return;
            const names = engines
                .map((engine) => engine?.name)
                .filter((name) => typeof name === 'string' && name.length > 0);
            if (!names.includes('literature'))
                names.push('literature');
            names.forEach((name) => {
                const exists = [...engineSelect.options].some((option) => option.value === name);
                if (exists)
                    return;
                const option = document.createElement('option');
                option.value = name;
                option.textContent = name;
                engineSelect.appendChild(option);
            });
        }
        catch {
            // Auto (router) remains available if the capability list cannot be read.
        }
    };
    void loadRunEngines();
})();
