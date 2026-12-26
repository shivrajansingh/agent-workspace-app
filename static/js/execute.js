(function () {
    'use strict';

    function $(id) {
        return document.getElementById(id);
    }

    let payload = { name: '', pipeline: { nodes: [] } };
    try {
        const dataElement = $('pipeline-data');
        payload = JSON.parse(dataElement.dataset.payload || '{}');
    } catch (err) {
        payload = { name: '', pipeline: { nodes: [] } };
    }
    const PIPELINE_NAME = payload.name || '';
    const PIPELINE_DATA = payload.pipeline || { nodes: [] };

    let startTime = null;
    let timerInterval = null;
    let completedSteps = 0;
    let totalSteps = 0;
    let activeRun = 0;

    function adminHeaders(extra) {
        const headers = Object.assign({}, extra || {});
        const token = sessionStorage.getItem('aw_admin_token');
        if (token) headers['X-Admin-Token'] = token;
        return headers;
    }

    async function responseError(res, fallback) {
        try {
            const data = await res.json();
            if (data && data.error) return data.error;
        } catch (err) {
            // Response was not JSON.
        }
        return fallback;
    }

    function termLine(type, text) {
        const body = $('terminalBody');
        const line = document.createElement('div');
        line.className = `terminal-line ${type}`;

        if (type === 'input' || type === 'system') {
            const prompt = document.createElement('span');
            prompt.className = 'terminal-prompt';
            prompt.textContent = '$';
            line.appendChild(prompt);
        } else if (type === 'step' || type === 'success' || type === 'error') {
            const icon = document.createElement('span');
            icon.className = `terminal-icon ${type}-icon`;
            icon.textContent = type === 'step' ? '\u25c6' : (type === 'success' ? '\u2713' : '\u2717');
            line.appendChild(icon);
        }

        const span = document.createElement('span');
        if (type === 'output') span.className = 'terminal-output';
        span.textContent = text === null || text === undefined ? '' : String(text);
        line.appendChild(span);
        body.appendChild(line);
        body.scrollTop = body.scrollHeight;
    }

    function termPreview(preview) {
        const body = $('terminalBody');
        const line = document.createElement('div');
        line.className = 'terminal-line output';
        const output = document.createElement('span');
        output.className = 'terminal-output';
        const details = document.createElement('details');
        const summary = document.createElement('summary');
        const text = String(preview || '');
        summary.textContent = `Show output (${text.length} chars)`;
        const pre = document.createElement('pre');
        pre.className = 'inline-pre';
        pre.textContent = text;
        details.appendChild(summary);
        details.appendChild(pre);
        output.appendChild(details);
        line.appendChild(output);
        body.appendChild(line);
        body.scrollTop = body.scrollHeight;
    }

    function setProgress(percent) {
        const clamped = Math.max(0, Math.min(100, percent));
        $('progressFill').style.width = `${clamped}%`;
    }

    function addStep(nodeId, index) {
        const step = document.createElement('div');
        step.className = 'progress-step';
        step.dataset.nodeId = nodeId;
        step.dataset.stepIndex = String(index);
        const circle = document.createElement('div');
        circle.className = 'step-circle';
        const label = document.createElement('span');
        label.className = 'step-label';
        label.textContent = nodeId;
        label.title = nodeId;
        step.appendChild(circle);
        step.appendChild(label);
        $('progressSteps').appendChild(step);
        totalSteps += 1;
    }

    function findStep(nodeId) {
        return Array.from(document.querySelectorAll('.progress-step'))
            .find(step => step.dataset.nodeId === nodeId) || null;
    }

    function markStepRunning(nodeId) {
        const step = findStep(nodeId);
        if (step && !step.classList.contains('completed') && !step.classList.contains('failed')) {
            step.classList.add('running');
        }
    }

    function completeStep(nodeId) {
        const step = findStep(nodeId);
        if (!step) return;
        const wasCompleted = step.classList.contains('completed');
        step.classList.remove('running');
        step.classList.add('completed');
        step.querySelector('.step-circle').textContent = '\u2713';
        if (!wasCompleted) {
            completedSteps += 1;
            setProgress(totalSteps > 0 ? Math.round((completedSteps / totalSteps) * 100) : 0);
        }
    }

    function failStep(nodeId) {
        const step = findStep(nodeId);
        if (!step) return;
        step.classList.remove('running');
        step.classList.add('failed');
        step.querySelector('.step-circle').textContent = '\u2717';
    }

    function startTimer() {
        stopTimer();
        startTime = Date.now();
        $('timerLabel').textContent = '00:00';
        timerInterval = setInterval(() => {
            const elapsed = Math.floor((Date.now() - startTime) / 1000);
            const minutes = String(Math.floor(elapsed / 60)).padStart(2, '0');
            const seconds = String(elapsed % 60).padStart(2, '0');
            $('timerLabel').textContent = `${minutes}:${seconds}`;
        }, 1000);
    }

    function stopTimer() {
        if (timerInterval) {
            clearInterval(timerInterval);
            timerInterval = null;
        }
    }

    function setStatus(label, state) {
        $('statusLabel').textContent = label;
        const dot = $('statusDot');
        dot.className = 'execute-pulse';
        if (state === 'running') dot.classList.add('running');
        else if (state === 'complete') dot.classList.add('complete');
        else if (state === 'error') dot.classList.add('error');
    }

    function showResult(result) {
        $('resultBox').textContent = JSON.stringify(result, null, 2);
        $('resultPanel').hidden = false;
    }

    function handleEvent(event) {
        switch (event.type) {
            case 'pipeline_start':
                termLine('system', `Pipeline has ${event.node_count} node(s). Entry point: ${event.entry_point || 'auto'}`);
                break;
            case 'node_loading':
                termLine('step', `Loading agent ${event.agent_name} for node ${event.node_id}...`);
                break;
            case 'node_start':
                termLine('divider', '\u2500'.repeat(40));
                markStepRunning(event.node_id);
                if (event.node_type === 'agent') {
                    termLine('step', `Node ${event.node_id} [agent] - Agent: ${event.agent_name}`);
                } else {
                    termLine('step', `Node ${event.node_id} [${event.node_type}]`);
                }
                break;
            case 'node_input':
                termLine('input', `  ${event.message}`);
                break;
            case 'node_complete':
                termLine('success', `  ${event.message}`);
                if (event.result_preview) termPreview(event.result_preview);
                completeStep(event.node_id);
                break;
            case 'node_error':
                termLine('error', `  ${event.message}`);
                failStep(event.node_id);
                setStatus('Error', 'error');
                stopTimer();
                return 'error';
            case 'pipeline_complete':
                termLine('divider', '\u2500'.repeat(60));
                termLine('success', 'Pipeline completed successfully.');
                setStatus('Complete', 'complete');
                setProgress(100);
                stopTimer();
                showResult(event.result);
                return 'complete';
            case 'pipeline_error':
                termLine('divider', '\u2500'.repeat(60));
                termLine('error', `Pipeline failed: ${event.message}`);
                setStatus('Error', 'error');
                stopTimer();
                return 'error';
            default:
                break;
        }
        return null;
    }

    function parseInitialState() {
        const raw = $('initialState').value.trim();
        if (!raw) return {};
        let parsed;
        try {
            parsed = JSON.parse(raw);
        } catch (err) {
            throw new Error(`Invalid initial state JSON: ${err.message}`);
        }
        if (parsed === null || typeof parsed !== 'object' || Array.isArray(parsed)) {
            throw new Error('Initial state must be a JSON object');
        }
        return parsed;
    }

    function prepareRun() {
        completedSteps = 0;
        totalSteps = 0;
        $('progressSteps').innerHTML = '';
        $('terminalBody').innerHTML = '';
        setProgress(0);
        $('resultPanel').hidden = true;
        $('resultBox').textContent = '';
        $('rerunBtn').disabled = true;
        termLine('system', `Initializing pipeline ${PIPELINE_NAME}...`);
        termLine('divider', '\u2500'.repeat(60));
        termLine('system', `Starting pipeline: ${PIPELINE_NAME}`);
        const nodes = Array.isArray(PIPELINE_DATA.nodes) ? PIPELINE_DATA.nodes : [];
        nodes.forEach((node, index) => addStep(node.id, index));
    }

    function processLine(line) {
        const trimmed = line.endsWith('\r') ? line.slice(0, -1) : line;
        if (!trimmed.startsWith('data:')) return null;
        let event;
        try {
            event = JSON.parse(trimmed.slice(5).trimStart());
        } catch (err) {
            return null;
        }
        return handleEvent(event);
    }

    async function runPipeline() {
        const runId = ++activeRun;
        let initialState;
        try {
            initialState = parseInitialState();
        } catch (err) {
            prepareRun();
            termLine('error', err.message);
            setStatus('Error', 'error');
            $('rerunBtn').disabled = false;
            return;
        }

        prepareRun();
        setStatus('Running...', 'running');
        startTimer();

        let failed = false;
        let finished = false;
        try {
            const res = await fetch(`/api/pipelines/${encodeURIComponent(PIPELINE_NAME)}/stream`, {
                method: 'POST',
                headers: adminHeaders({ 'Content-Type': 'application/json' }),
                body: JSON.stringify({ initial_state: initialState }),
            });
            if (runId !== activeRun) return;
            if (!res.ok) {
                throw new Error(await responseError(res, `Request failed (${res.status})`));
            }
            if (!res.body) {
                throw new Error('Streaming is not supported by this browser.');
            }

            const reader = res.body.getReader();
            const decoder = new TextDecoder();
            let buffer = '';
            while (true) {
                const chunk = await reader.read();
                if (runId !== activeRun) {
                    try { await reader.cancel(); } catch (err) { /* ignore */ }
                    return;
                }
                if (chunk.done) break;
                buffer += decoder.decode(chunk.value, { stream: true });
                const lines = buffer.split('\n');
                buffer = lines.pop() || '';
                for (const line of lines) {
                    const outcome = processLine(line);
                    if (outcome === 'error') failed = true;
                    if (outcome === 'complete') finished = true;
                }
            }
            buffer += decoder.decode();
            if (buffer.trim()) {
                const outcome = processLine(buffer);
                if (outcome === 'error') failed = true;
                if (outcome === 'complete') finished = true;
            }
        } catch (err) {
            if (runId === activeRun) {
                failed = true;
                termLine('divider', '\u2500'.repeat(60));
                termLine('error', `Pipeline failed: ${err.message || 'Network error'}`);
                setStatus('Error', 'error');
            }
        } finally {
            if (runId === activeRun) {
                stopTimer();
                $('rerunBtn').disabled = false;
                if (!failed && !finished) {
                    termLine('divider', '\u2500'.repeat(60));
                    termLine('error', 'Stream ended before the pipeline reported completion.');
                    setStatus('Error', 'error');
                }
            }
        }
    }

    async function copyResult() {
        const text = $('resultBox').textContent;
        const button = $('copyResultBtn');
        if (!text) return;
        try {
            if (navigator.clipboard && window.isSecureContext) {
                await navigator.clipboard.writeText(text);
            } else {
                const helper = document.createElement('textarea');
                helper.value = text;
                helper.setAttribute('readonly', '');
                helper.style.position = 'fixed';
                helper.style.opacity = '0';
                document.body.appendChild(helper);
                helper.select();
                const copied = document.execCommand('copy');
                helper.remove();
                if (!copied) throw new Error('copy failed');
            }
            button.textContent = 'Copied!';
            setTimeout(() => { button.textContent = 'Copy JSON'; }, 1500);
        } catch (err) {
            button.textContent = 'Copy failed';
            setTimeout(() => { button.textContent = 'Copy JSON'; }, 1500);
        }
    }

    $('rerunBtn').addEventListener('click', runPipeline);
    $('copyResultBtn').addEventListener('click', copyResult);
    runPipeline();
})();
