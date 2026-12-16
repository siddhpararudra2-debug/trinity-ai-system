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
    const PLAN_TIMEOUT_MS = 180000;
    const REQUEST_TIMEOUT_MS = 30000;
    const UPLOAD_TIMEOUT_MS = 60000;
    const JOB_POLL_TIMEOUT_MS = 120000;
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
    const delay = (ms) => new Promise((resolve) => window.setTimeout(resolve, ms));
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
    const streamPlan = async (text) => {
        const controller = new AbortController();
        let timedOut = false;
        const timer = window.setTimeout(() => {
            timedOut = true;
            controller.abort();
        }, PLAN_TIMEOUT_MS);
        try {
            const response = await fetch(apiUrl('/intelligence/stream-plan'), {
                method: 'POST',
                headers: JSON_HEADERS,
                body: JSON.stringify({ text }),
                signal: controller.signal
            });
            if (!response.ok) {
                throw errorFromPayload(await readBody(response), 'planner_failed', response.status);
            }
            if (!response.body) {
                throw new ApiError('stream_unavailable', 'This browser could not read the planner stream.');
            }
            const reader = response.body.getReader();
            const decoder = new TextDecoder();
            let buffer = '';
            let final = null;
            for (;;) {
                const { done, value } = await reader.read();
                if (done)
                    break;
                buffer = (buffer + decoder.decode(value, { stream: true })).replace(/\r\n/g, '\n');
                let boundary = buffer.indexOf('\n\n');
                while (boundary >= 0) {
                    const block = buffer.slice(0, boundary);
                    buffer = buffer.slice(boundary + 2);
                    for (const line of block.split('\n')) {
                        if (!line.startsWith('data:'))
                            continue;
                        const raw = line.slice(5).trim();
                        if (!raw)
                            continue;
                        let frame = null;
                        try {
                            frame = JSON.parse(raw);
                        }
                        catch {
                            continue;
                        }
                        if (frame.type === 'error') {
                            throw errorFromPayload(frame, 'planner_error');
                        }
                        if (frame.type === 'final')
                            final = frame;
                    }
                    boundary = buffer.indexOf('\n\n');
                }
            }
            if (timedOut)
                throw new TimeoutError('timeout');
            if (!final)
                throw new ApiError('stream_incomplete', 'The planner closed before returning a result.');
            return final;
        }
        catch (error) {
            if (timedOut)
                throw new TimeoutError('timeout');
            throw error;
        }
        finally {
            window.clearTimeout(timer);
            controller.abort();
        }
    };
    const waitForJob = async (jobId) => {
        const deadline = Date.now() + JOB_POLL_TIMEOUT_MS;
        let interval = 400;
        for (;;) {
            const job = await requestJson(`/jobs/${encodeURIComponent(jobId)}`);
            if (job.status === 'completed' || job.status === 'failed')
                return job;
            if (Date.now() >= deadline)
                throw new TimeoutError('timeout');
            await delay(interval);
            interval = Math.min(Math.round(interval * 1.5), 2000);
        }
    };
    const executeWorkflow = async (nodes) => {
        const payload = {
            nodes: nodes.map((node) => ({
                id: node.id,
                engine: node.engine,
                operation: node.operation,
                parameters: node.parameters || {},
                dependencies: node.dependencies || []
            }))
        };
        const response = await requestJson('/workflows/execute', { method: 'POST', headers: JSON_HEADERS, body: JSON.stringify(payload) }, PLAN_TIMEOUT_MS);
        const results = response.nodes || [];
        const completed = results.filter((node) => node.status !== 'failed');
        const last = [...completed].reverse().find((node) => Boolean(node.job_id));
        const planNode = last ? nodes.find((node) => node.id === last.id) : undefined;
        let job = null;
        let result = {};
        if (last?.job_id) {
            job = await waitForJob(last.job_id);
            result = job.result || {};
        }
        const errors = [...(response.errors || []), ...results.flatMap((node) => node.errors || [])];
        const failed = response.success === false || results.some((node) => node.status === 'failed');
        return {
            envelope: {
                success: !failed,
                engine: planNode?.engine || nodes[nodes.length - 1]?.engine,
                operation: planNode?.operation || nodes[nodes.length - 1]?.operation,
                result,
                artifacts: results.flatMap((node) => node.artifacts || []),
                validation: null,
                errors,
                job_id: last?.job_id
            },
            job
        };
    };
    const failureFrom = (envelope, job) => {
        const primary = envelope.errors?.find((item) => item && item.message) || job?.error || null;
        if (!primary && envelope.success !== false && job?.status !== 'failed')
            return null;
        return {
            code: String(primary?.code || 'job_failed'),
            message: String(primary?.message || 'The request could not be completed.'),
            ...(primary && hasDetails(primary.details) ? { details: primary.details } : {})
        };
    };
    const resolveDataStatus = async (envelope, job) => {
        const direct = envelope.data_status
            || envelope.result?.data_status
            || job?.result?.data_status;
        if (typeof direct === 'string' && direct)
            return direct;
        // The parts/fabs catalogs are the verified-data source. PCB and firmware
        // results quote those catalogs, so read their status header/rows rather
        // than guessing a badge.
        const engine = envelope.engine || '';
        if (!['pcb', 'firmware', 'parts'].includes(engine))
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
    const successSummary = (envelope, planSummary) => {
        const result = envelope.result || {};
        if (typeof result.summary === 'string' && result.summary.trim())
            return result.summary.trim();
        if (typeof result.answer === 'string' && result.answer.trim())
            return result.answer.trim();
        if (typeof result.message === 'string' && result.message.trim())
            return result.message.trim();
        if (typeof result.name === 'string' && envelope.engine === 'firmware') {
            return `Created the firmware project ${result.name}.`;
        }
        if (typeof result.type === 'string') {
            const type = result.type.replace(/_/g, ' ');
            const extras = [];
            if (typeof result.triangle_count === 'number')
                extras.push(`${result.triangle_count} triangles`);
            if (Array.isArray(result.bounding_box_mm))
                extras.push('geometry checked');
            return `Created the ${type}.${extras.length ? ` ${extras.join(', ')}.` : ''}`;
        }
        if (envelope.engine === 'pcb' && typeof result.component_count === 'number') {
            return `Created the PCB with ${result.component_count} component${result.component_count === 1 ? '' : 's'}.`;
        }
        if (planSummary.trim())
            return planSummary.trim();
        return `Completed ${envelope.engine || 'the engine'} ${envelope.operation || 'run'}.`;
    };
    const generateReply = async (text) => {
        const final = await streamPlan(text);
        let envelope;
        let job = null;
        if (final.job) {
            envelope = final.job;
            if (envelope.job_id) {
                job = await waitForJob(envelope.job_id);
                envelope = { ...envelope, result: { ...(envelope.result || {}), ...(job.result || {}) } };
            }
        }
        else {
            const nodes = final.plan?.nodes || [];
            if (!nodes.length) {
                throw new ApiError('empty_plan', 'Trinity planned no executable steps for that request.');
            }
            const executed = await executeWorkflow(nodes);
            envelope = executed.envelope;
            job = executed.job;
        }
        const artifacts = (envelope.artifacts || []).filter((artifact) => Boolean(artifact?.artifact_id));
        const validation = envelope.validation || null;
        const failure = failureFrom(envelope, job);
        if (failure) {
            return { content: failure.message, artifacts, validation, dataStatus: null, error: failure };
        }
        const dataStatus = await resolveDataStatus(envelope, job);
        return {
            content: successSummary(envelope, final.plan?.summary || ''),
            artifacts,
            validation,
            dataStatus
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
    const handlePrompt = async (chatId, entered, files) => {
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
            const reply = await generateReply(entered);
            persistAssistant(chatId, {
                role: 'assistant',
                content: reply.content,
                ...(reply.artifacts.length ? { artifacts: reply.artifacts } : {}),
                ...(reply.validation ? { validation: reply.validation } : {}),
                ...(reply.dataStatus ? { dataStatus: reply.dataStatus } : {}),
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
        selectedFiles = [];
        fileInput.value = '';
        renderAttachmentQueue();
        input.value = '';
        input.focus();
        void handlePrompt(responseChatId, entered, attachedFiles);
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
})();
