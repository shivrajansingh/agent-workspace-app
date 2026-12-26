const API = '';
const state = {
    status: null,
    agents: [],
    pipelines: [],
    settings: null,
};
let currentPipelineNodes = [];
let currentPipelineEdges = [];
let currentPipelineConditionalEdges = [];
let toastTimer = null;

function $(id) {
    return document.getElementById(id);
}

function esc(value) {
    const div = document.createElement('div');
    div.textContent = value === null || value === undefined ? '' : String(value);
    return div.innerHTML;
}

function adminHeaders(extra) {
    const headers = Object.assign({}, extra || {});
    const token = sessionStorage.getItem('aw_admin_token');
    if (token) headers['X-Admin-Token'] = token;
    return headers;
}

function apiFetch(url, options = {}) {
    const opts = Object.assign({}, options);
    opts.headers = adminHeaders(opts.headers);
    return fetch(url, opts);
}

function canEdit() {
    return !!(state.status && state.status.can_edit);
}

function canExecute() {
    return !!(state.status && state.status.can_execute);
}

function showToast(message, type = 'info') {
    const toast = $('toast');
    toast.textContent = message;
    toast.className = `toast ${type} show`;
    if (toastTimer) clearTimeout(toastTimer);
    toastTimer = setTimeout(() => toast.classList.remove('show'), 3200);
}

async function errorMessage(res, fallback) {
    try {
        const data = await res.json();
        if (data && data.error) return data.error;
    } catch (err) {
        // Response was not JSON.
    }
    return fallback;
}

function applyStatus() {
    const status = state.status;
    if (!status) return;

    const banner = $('modeBanner');
    banner.hidden = false;
    banner.className = `mode-banner ${status.demo_mode ? 'demo' : 'live'}`;
    let bannerText = status.demo_mode
        ? 'Demo mode: pipelines return deterministic responses without API keys.'
        : 'Live mode: pipelines call your configured LLM provider.';
    if (status.admin_required && !status.admin_authorized) {
        bannerText += ' Admin access is locked; enter the token in Settings to edit or run.';
    } else if (status.read_only) {
        bannerText += ' Read-only deployment: editing and settings changes are disabled.';
    }
    $('modeBannerText').textContent = bannerText;

    const editable = !!status.can_edit;
    $('newAgentBtn').disabled = !editable;
    $('newPipelineBtn').disabled = !editable;

    const note = $('settingsNote');
    let noteText = '';
    if (!status.can_persist_settings) {
        noteText = 'Settings cannot be saved on this deployment. Configure the API keys and options as environment variables in your hosting dashboard.';
    } else if (!editable) {
        noteText = status.admin_required && !status.admin_authorized
            ? 'Enter the admin token below to edit settings.'
            : 'Settings are read-only on this deployment.';
    }
    note.hidden = !noteText;
    note.textContent = noteText;
    $('settingsSaveBtn').disabled = !(status.can_persist_settings && editable);

    const adminSection = $('adminSection');
    adminSection.hidden = !status.admin_required;
    if (status.admin_required) {
        $('adminHelp').textContent = status.admin_authorized
            ? 'Admin access is unlocked for this browser session. Lock it when you are finished.'
            : 'This deployment requires an admin token for editing and pipeline runs. The token is kept only in this browser session.';
        $('adminToggleBtn').textContent = status.admin_authorized ? 'Lock' : 'Unlock';
        $('adminTokenInput').disabled = !!status.admin_authorized;
        if (status.admin_authorized) $('adminTokenInput').value = '';
    }
}

async function loadStatus() {
    try {
        const res = await apiFetch(`${API}/api/status`);
        if (!res.ok) throw new Error('status request failed');
        state.status = await res.json();
    } catch (err) {
        state.status = {
            app_name: 'Agent Workspace',
            mode: 'demo',
            demo_mode: true,
            read_only: true,
            can_edit: false,
            can_execute: false,
            admin_required: false,
            admin_authorized: true,
            can_persist_settings: false,
        };
        showToast('Could not load application status', 'error');
    }
    applyStatus();
}

async function refreshAll() {
    await loadStatus();
    await Promise.all([loadAgents(), loadPipelines(), loadSettings()]);
}

/* Agents */

async function loadAgents() {
    try {
        const res = await apiFetch(`${API}/api/agents`);
        if (!res.ok) throw new Error(await errorMessage(res, 'Failed to load agents'));
        const data = await res.json();
        state.agents = Array.isArray(data) ? data : [];
    } catch (err) {
        state.agents = [];
        showToast(err.message || 'Failed to load agents', 'error');
    }
    renderAgents();
}

function renderAgents() {
    const grid = $('agentGrid');
    const empty = $('agentsEmpty');
    if (!state.agents.length) {
        grid.innerHTML = '';
        empty.hidden = false;
        return;
    }
    empty.hidden = true;
    const editable = canEdit();

    grid.innerHTML = state.agents.map((agent, index) => {
        const tools = [];
        if (agent.use_builtin_tools) tools.push('builtin');
        if (agent.disabled_tools && agent.disabled_tools.length) {
            tools.push(`-${agent.disabled_tools.join(', ')}`);
        }
        const prompt = agent.system_prompt || 'No system prompt';
        const preview = prompt.length > 160 ? `${prompt.substring(0, 160)}...` : prompt;
        const actions = editable
            ? `<div class="agent-card-actions">
                    <button class="btn btn-ghost btn-sm" type="button" data-agent-action="edit" data-index="${index}">Edit</button>
                    <button class="btn btn-accent btn-sm" type="button" data-agent-action="instantiate" data-index="${index}">Instantiate</button>
                    <button class="btn btn-danger btn-sm" type="button" data-agent-action="delete" data-index="${index}">Delete</button>
               </div>`
            : '<div class="readonly-note">Read-only view</div>';

        return `
        <div class="agent-card">
            <div class="agent-card-header">
                <div class="agent-card-name">${esc(agent.name)}</div>
                <div class="agent-card-provider">${esc(agent.provider || 'default')}</div>
            </div>
            <div class="agent-card-prompt">${esc(preview)}</div>
            <div class="agent-card-meta">
                ${tools.map(t => `<span class="tag${t === 'builtin' ? ' accent' : ''}">${esc(t)}</span>`).join('')}
                ${agent.capabilities ? `<span class="tag">${esc(agent.capabilities)}</span>` : ''}
            </div>
            ${actions}
        </div>`;
    }).join('');
}

function openAgentModal(agent = null) {
    if (!canEdit()) {
        showToast('Editing is not available in this deployment', 'error');
        return;
    }
    $('agentModal').classList.add('open');
    $('agentForm').reset();
    $('agentOriginalName').value = '';
    $('agentBuiltinTools').checked = true;
    $('agentModalTitle').textContent = 'New Agent';
    $('agentSubmitBtn').textContent = 'Create Agent';

    if (agent) {
        $('agentOriginalName').value = agent.name;
        $('agentName').value = agent.name;
        $('agentPrompt').value = agent.system_prompt || '';
        $('agentProvider').value = agent.provider || '';
        $('agentCapabilities').value = agent.capabilities || '';
        $('agentBuiltinTools').checked = agent.use_builtin_tools !== false;
        $('agentDisabledTools').value = (agent.disabled_tools || []).join(', ');
        $('agentCheckpointDir').value = agent.checkpoint_dir || '';
        $('agentModalTitle').textContent = 'Edit Agent';
        $('agentSubmitBtn').textContent = 'Update Agent';
    }
}

function closeModal(id) {
    $(id).classList.remove('open');
}

async function editAgent(agent) {
    const res = await apiFetch(`${API}/api/agents/${encodeURIComponent(agent.name)}`);
    if (!res.ok) {
        showToast(await errorMessage(res, 'Agent not found'), 'error');
        return;
    }
    openAgentModal(await res.json());
}

async function saveAgent(event) {
    event.preventDefault();
    if (!canEdit()) {
        showToast('Editing is not available in this deployment', 'error');
        return;
    }
    const original = $('agentOriginalName').value;
    const isEdit = !!original;
    const payload = {
        name: $('agentName').value.trim(),
        system_prompt: $('agentPrompt').value,
        provider: $('agentProvider').value || null,
        use_builtin_tools: $('agentBuiltinTools').checked,
        disabled_tools: $('agentDisabledTools').value.split(',').map(item => item.trim()).filter(Boolean),
        capabilities: $('agentCapabilities').value.trim(),
        checkpoint_dir: $('agentCheckpointDir').value.trim(),
    };
    const url = isEdit ? `${API}/api/agents/${encodeURIComponent(original)}` : `${API}/api/agents`;
    const button = $('agentSubmitBtn');
    button.disabled = true;
    try {
        const res = await apiFetch(url, {
            method: isEdit ? 'PUT' : 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(payload),
        });
        if (!res.ok) {
            showToast(await errorMessage(res, 'Error saving agent'), 'error');
            return;
        }
        showToast(isEdit ? 'Agent updated' : 'Agent created', 'success');
        closeModal('agentModal');
        await loadAgents();
    } catch (err) {
        showToast('Network error while saving agent', 'error');
    } finally {
        button.disabled = false;
    }
}

async function deleteAgent(agent) {
    if (!confirm(`Delete agent "${agent.name}"?`)) return;
    const res = await apiFetch(`${API}/api/agents/${encodeURIComponent(agent.name)}`, { method: 'DELETE' });
    if (res.ok) {
        showToast('Agent deleted', 'success');
        await loadAgents();
    } else {
        showToast(await errorMessage(res, 'Error deleting agent'), 'error');
    }
}

async function instantiateAgent(agent) {
    const res = await apiFetch(`${API}/api/agents/${encodeURIComponent(agent.name)}/instantiate`, { method: 'POST' });
    if (res.ok) {
        const data = await res.json();
        showToast(`${data.message}${data.mode === 'demo' ? ' (demo)' : ''}`, 'success');
    } else {
        showToast(await errorMessage(res, 'Error instantiating agent'), 'error');
    }
}

/* Pipelines */

async function loadPipelines() {
    try {
        const res = await apiFetch(`${API}/api/pipelines`);
        if (!res.ok) throw new Error(await errorMessage(res, 'Failed to load pipelines'));
        const data = await res.json();
        state.pipelines = Array.isArray(data) ? data : [];
    } catch (err) {
        state.pipelines = [];
        showToast(err.message || 'Failed to load pipelines', 'error');
    }
    renderPipelines();
}

function renderPipelines() {
    const grid = $('pipelineGrid');
    const empty = $('pipelinesEmpty');
    if (!state.pipelines.length) {
        grid.innerHTML = '';
        empty.hidden = false;
        return;
    }
    empty.hidden = true;
    const editable = canEdit();
    const executable = canExecute();

    grid.innerHTML = state.pipelines.map((pipeline, index) => {
        const nodeCount = pipeline.nodes ? pipeline.nodes.length : 0;
        const desc = pipeline.description || 'No description';
        const runDisabled = executable ? '' : ' disabled title="Pipeline runs are locked on this deployment"';
        const editButtons = editable
            ? `<button class="btn btn-ghost btn-sm" type="button" data-pipeline-action="edit" data-index="${index}">Edit</button>
               <button class="btn btn-danger btn-sm" type="button" data-pipeline-action="delete" data-index="${index}">Delete</button>`
            : '';
        return `
        <div class="pipeline-card">
            <div class="pipeline-card-name">${esc(pipeline.name)}</div>
            <div class="pipeline-card-desc">${esc(desc)}</div>
            <div class="pipeline-card-stats">
                <span class="pipeline-stat"><strong>${nodeCount}</strong> nodes</span>
                <span class="pipeline-stat">Entry: <strong>${esc(pipeline.entry_point || 'none')}</strong></span>
            </div>
            <div class="pipeline-card-actions">
                <button class="btn btn-accent btn-sm" type="button" data-pipeline-action="run" data-index="${index}"${runDisabled}>Run</button>
                ${editButtons}
            </div>
        </div>`;
    }).join('');
}

async function loadAgentDropdown() {
    const select = $('nodeAgent');
    select.innerHTML = '<option value="">Select an agent...</option>';
    let agents = state.agents;
    if (!agents.length) {
        try {
            const res = await apiFetch(`${API}/api/agents`);
            if (res.ok) agents = await res.json();
        } catch (err) {
            agents = [];
        }
    }
    (agents || []).forEach(agent => {
        const option = document.createElement('option');
        option.value = agent.name;
        option.textContent = agent.name + (agent.provider ? ` (${agent.provider})` : '');
        select.appendChild(option);
    });
    if (!select.options.length) {
        select.innerHTML = '<option value="">No agents available</option>';
    }
    updateNodeForm();
}

function updateNodeForm() {
    const type = $('nodeType').value;
    const agentSelect = $('nodeAgent');
    const label = $('nodePromptLabel');
    const prompt = $('nodePrompt');
    if (type === 'agent') {
        agentSelect.disabled = false;
        label.innerHTML = 'Prompt Template <span class="hint">({field} inserts a state value)</span>';
        prompt.placeholder = 'Process this input: {collect}';
    } else {
        agentSelect.disabled = true;
        agentSelect.value = '';
        label.innerHTML = 'Action Value Template <span class="hint">(rendered from state; no Python code)</span>';
        prompt.placeholder = 'Draft prepared from {collect}';
    }
}

function openPipelineModal(pipeline = null) {
    if (!canEdit()) {
        showToast('Editing is not available in this deployment', 'error');
        return;
    }
    $('pipelineModal').classList.add('open');
    currentPipelineNodes = [];
    currentPipelineEdges = [];
    currentPipelineConditionalEdges = [];
    $('pipelineOriginalName').value = '';
    $('pipelineName').value = '';
    $('pipelineDesc').value = '';
    $('pipelineEntryPoint').value = '';
    $('nodeId').value = '';
    $('nodePrompt').value = '';
    $('nodeType').value = 'agent';
    $('edgeFrom').value = '';
    $('edgeTo').value = '';
    $('routeFrom').value = '';
    $('routeField').value = '';
    $('routeValue').value = '';
    $('routeTarget').value = '';
    $('routeElse').value = '';
    $('pipelineModalTitle').textContent = 'New Pipeline';

    if (pipeline) {
        $('pipelineOriginalName').value = pipeline.name;
        $('pipelineName').value = pipeline.name;
        $('pipelineDesc').value = pipeline.description || '';
        $('pipelineEntryPoint').value = pipeline.entry_point || '';
        currentPipelineNodes = JSON.parse(JSON.stringify(pipeline.nodes || []));
        currentPipelineEdges = JSON.parse(JSON.stringify(pipeline.edges || []));
        currentPipelineConditionalEdges = JSON.parse(JSON.stringify(pipeline.conditional_edges || []));
        $('pipelineModalTitle').textContent = 'Edit Pipeline';
    }
    loadAgentDropdown();
    renderPipelineEditor();
}

function ruleLabel(rule) {
    if (rule.default) return `otherwise -> ${rule.target}`;
    const check = Object.prototype.hasOwnProperty.call(rule, 'contains')
        ? `contains "${rule.contains}"`
        : `equals "${rule.value}"`;
    return `${rule.field} ${check} -> ${rule.target}`;
}

function renderPipelineEditor() {
    const nodeList = $('pipelineNodeList');
    const edgeList = $('pipelineEdgeList');
    const routeList = $('pipelineRouteList');

    if (currentPipelineNodes.length) {
        nodeList.innerHTML = currentPipelineNodes.map((node, index) => {
            const typeClass = node.type === 'action' ? 'action' : 'agent';
            let info = `<span class="node-item-type ${typeClass}">${typeClass}</span><strong>${esc(node.id)}</strong>`;
            if (node.type === 'agent' && node.agent_name) {
                info += ` <span class="edge-item-arrow">&rarr;</span> <span class="text-muted">${esc(node.agent_name)}</span>`;
            }
            return `<div class="node-item">
                <div class="node-item-info">${info}</div>
                <button class="btn btn-danger btn-sm" type="button" data-remove-node="${index}">Remove</button>
            </div>`;
        }).join('');
    } else {
        nodeList.innerHTML = '<p class="text-muted">No nodes yet.</p>';
    }

    if (currentPipelineEdges.length) {
        edgeList.innerHTML = currentPipelineEdges.map((edge, index) => `
            <div class="edge-item">
                <div class="edge-item-info"><strong>${esc(edge.from)}</strong> <span class="edge-item-arrow">&rarr;</span> <strong>${esc(edge.to)}</strong></div>
                <button class="btn btn-danger btn-sm" type="button" data-remove-edge="${index}">Remove</button>
            </div>`).join('');
    } else {
        edgeList.innerHTML = '<p class="text-muted">No edges yet.</p>';
    }

    if (currentPipelineConditionalEdges.length) {
        routeList.innerHTML = currentPipelineConditionalEdges.map((route, index) => {
            const rules = (route.conditions || []).map(rule => esc(ruleLabel(rule))).join(' &nbsp;|&nbsp; ');
            return `<div class="edge-item route-item">
                <div class="edge-item-info"><strong>${esc(route.from)}</strong>: ${rules}</div>
                <button class="btn btn-danger btn-sm" type="button" data-remove-route="${index}">Remove</button>
            </div>`;
        }).join('');
    } else {
        routeList.innerHTML = '<p class="text-muted">No conditional routes yet.</p>';
    }
}

function addNodeToPipeline() {
    const id = $('nodeId').value.trim();
    const type = $('nodeType').value;
    const agentName = $('nodeAgent').value.trim();
    const prompt = $('nodePrompt').value.trim();
    if (!id) {
        showToast('Node ID is required', 'error');
        return;
    }
    if (currentPipelineNodes.some(node => node.id === id)) {
        showToast('Node ID already exists', 'error');
        return;
    }
    let node;
    if (type === 'agent') {
        if (!agentName) {
            showToast('Select an agent for an agent node', 'error');
            return;
        }
        node = { id, type: 'agent', agent_name: agentName, prompt_template: prompt };
    } else {
        node = { id, type: 'action', output_key: id, value_template: prompt };
    }
    currentPipelineNodes.push(node);
    $('nodeId').value = '';
    $('nodePrompt').value = '';
    $('nodeAgent').value = '';
    renderPipelineEditor();
}

function removeNodeFromEditor(index) {
    const removed = currentPipelineNodes[index];
    if (!removed) return;
    const nodeId = removed.id;
    currentPipelineNodes.splice(index, 1);
    currentPipelineEdges = currentPipelineEdges.filter(edge => edge.from !== nodeId && edge.to !== nodeId);
    currentPipelineConditionalEdges = currentPipelineConditionalEdges.filter(route => {
        if (route.from === nodeId) return false;
        return !(route.conditions || []).some(rule => rule.target === nodeId);
    });
    if ($('pipelineEntryPoint').value.trim() === nodeId) $('pipelineEntryPoint').value = '';
    renderPipelineEditor();
}

function addEdgeToPipeline() {
    const from = $('edgeFrom').value.trim();
    const to = $('edgeTo').value.trim();
    if (!from || !to) {
        showToast('From and To are required', 'error');
        return;
    }
    const nodeIds = new Set(currentPipelineNodes.map(node => node.id));
    if (!nodeIds.has(from) || !nodeIds.has(to)) {
        showToast('Edges must reference nodes in this pipeline', 'error');
        return;
    }
    if (currentPipelineEdges.some(edge => edge.from === from && edge.to === to)) {
        showToast('Edge already exists', 'error');
        return;
    }
    currentPipelineEdges.push({ from, to });
    $('edgeFrom').value = '';
    $('edgeTo').value = '';
    renderPipelineEditor();
}

function removeEdgeFromEditor(index) {
    currentPipelineEdges.splice(index, 1);
    renderPipelineEditor();
}

function addConditionalRoute() {
    const from = $('routeFrom').value.trim();
    const field = $('routeField').value.trim();
    const value = $('routeValue').value.trim();
    const target = $('routeTarget').value.trim();
    const otherwise = $('routeElse').value.trim();
    if (!from) {
        showToast('From node is required', 'error');
        return;
    }
    const nodeIds = new Set(currentPipelineNodes.map(node => node.id));
    if (!nodeIds.has(from)) {
        showToast('From node must be a node in this pipeline', 'error');
        return;
    }
    if (!field && !otherwise) {
        showToast('Enter a state field with a target, or an otherwise target', 'error');
        return;
    }
    const rules = [];
    if (field) {
        if (!target) {
            showToast('Go To node is required for the condition', 'error');
            return;
        }
        if (target !== 'END' && !nodeIds.has(target)) {
            showToast('Go To node must be a node in this pipeline or END', 'error');
            return;
        }
        rules.push({ field, value, target });
    }
    if (otherwise) {
        if (otherwise !== 'END' && !nodeIds.has(otherwise)) {
            showToast('Otherwise node must be a node in this pipeline or END', 'error');
            return;
        }
        rules.push({ default: true, target: otherwise });
    }
    currentPipelineConditionalEdges.push({
        from,
        condition_name: field || 'otherwise',
        conditions: rules,
    });
    $('routeFrom').value = '';
    $('routeField').value = '';
    $('routeValue').value = '';
    $('routeTarget').value = '';
    $('routeElse').value = '';
    renderPipelineEditor();
}

function removeRouteFromEditor(index) {
    currentPipelineConditionalEdges.splice(index, 1);
    renderPipelineEditor();
}

async function editPipeline(pipeline) {
    const res = await apiFetch(`${API}/api/pipelines/${encodeURIComponent(pipeline.name)}`);
    if (!res.ok) {
        showToast(await errorMessage(res, 'Pipeline not found'), 'error');
        return;
    }
    openPipelineModal(await res.json());
}

async function savePipeline() {
    if (!canEdit()) {
        showToast('Editing is not available in this deployment', 'error');
        return;
    }
    const original = $('pipelineOriginalName').value;
    const isEdit = !!original;
    const name = $('pipelineName').value.trim();
    if (!name) {
        showToast('Pipeline name is required', 'error');
        return;
    }
    const payload = {
        name,
        description: $('pipelineDesc').value.trim(),
        nodes: currentPipelineNodes,
        edges: currentPipelineEdges,
        conditional_edges: currentPipelineConditionalEdges,
        entry_point: $('pipelineEntryPoint').value.trim(),
    };
    const url = isEdit ? `${API}/api/pipelines/${encodeURIComponent(original)}` : `${API}/api/pipelines`;
    const button = $('savePipelineBtn');
    button.disabled = true;
    try {
        const res = await apiFetch(url, {
            method: isEdit ? 'PUT' : 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(payload),
        });
        if (!res.ok) {
            showToast(await errorMessage(res, 'Error saving pipeline'), 'error');
            return;
        }
        showToast(isEdit ? 'Pipeline updated' : 'Pipeline created', 'success');
        closeModal('pipelineModal');
        await loadPipelines();
    } catch (err) {
        showToast('Network error while saving pipeline', 'error');
    } finally {
        button.disabled = false;
    }
}

async function deletePipeline(pipeline) {
    if (!confirm(`Delete pipeline "${pipeline.name}"?`)) return;
    const res = await apiFetch(`${API}/api/pipelines/${encodeURIComponent(pipeline.name)}`, { method: 'DELETE' });
    if (res.ok) {
        showToast('Pipeline deleted', 'success');
        await loadPipelines();
    } else {
        showToast(await errorMessage(res, 'Error deleting pipeline'), 'error');
    }
}

/* Settings */

function setSelectValue(select, value) {
    const exists = Array.from(select.options).some(option => option.value === value);
    select.value = exists ? value : select.options[0].value;
}

function setKeyPlaceholder(inputId, isSet) {
    $(inputId).placeholder = isSet ? 'Configured - leave blank to keep' : 'Not set';
}

async function loadSettings() {
    try {
        const res = await apiFetch(`${API}/api/settings`);
        if (!res.ok) throw new Error(await errorMessage(res, 'Failed to load settings'));
        const settings = await res.json();
        state.settings = settings;
        setSelectValue($('settingsProvider'), settings.provider || 'openai');
        ['openai', 'anthropic', 'gemini', 'vertex'].forEach(name => {
            const prefix = name.charAt(0).toUpperCase() + name.slice(1);
            const keyInput = $(`settings${prefix}Key`);
            keyInput.value = '';
            setKeyPlaceholder(`settings${prefix}Key`, !!settings[`${name}_api_key_set`]);
            $(`settings${prefix}Model`).value = settings[`${name}_model`] || '';
            $(`settings${prefix}Url`).value = settings[`${name}_base_url`] || '';
        });
        $('settingsMaxIter').value = settings.max_iterations || '25';
        setSelectValue($('settingsLogLevel'), (settings.log_level || 'INFO').toUpperCase());
    } catch (err) {
        showToast(err.message || 'Failed to load settings', 'error');
    }
}

async function saveSettings() {
    const status = state.status;
    if (!status || !status.can_edit || !status.can_persist_settings) {
        showToast('Settings cannot be saved on this deployment', 'error');
        return;
    }
    const payload = {
        provider: $('settingsProvider').value,
        openai_api_key: $('settingsOpenaiKey').value,
        openai_model: $('settingsOpenaiModel').value,
        openai_base_url: $('settingsOpenaiUrl').value,
        anthropic_api_key: $('settingsAnthropicKey').value,
        anthropic_model: $('settingsAnthropicModel').value,
        anthropic_base_url: $('settingsAnthropicUrl').value,
        gemini_api_key: $('settingsGeminiKey').value,
        gemini_model: $('settingsGeminiModel').value,
        gemini_base_url: $('settingsGeminiUrl').value,
        vertex_api_key: $('settingsVertexKey').value,
        vertex_model: $('settingsVertexModel').value,
        vertex_base_url: $('settingsVertexUrl').value,
        max_iterations: $('settingsMaxIter').value,
        log_level: $('settingsLogLevel').value,
    };
    const button = $('settingsSaveBtn');
    button.disabled = true;
    try {
        const res = await apiFetch(`${API}/api/settings`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(payload),
        });
        if (res.ok) {
            const data = await res.json();
            showToast(data.message || 'Settings saved', 'success');
            await loadSettings();
        } else {
            showToast(await errorMessage(res, 'Error saving settings'), 'error');
        }
    } catch (err) {
        showToast('Network error while saving settings', 'error');
    } finally {
        if (state.status) {
            button.disabled = !(state.status.can_persist_settings && state.status.can_edit);
        }
    }
}

async function toggleAdmin() {
    const status = state.status;
    if (!status || !status.admin_required) return;
    if (status.admin_authorized) {
        sessionStorage.removeItem('aw_admin_token');
        await refreshAll();
        showToast('Admin access locked', 'info');
        return;
    }
    const input = $('adminTokenInput');
    const token = input.value.trim();
    if (!token) {
        showToast('Enter the admin token', 'error');
        return;
    }
    sessionStorage.setItem('aw_admin_token', token);
    await refreshAll();
    if (!state.status || !state.status.admin_authorized) {
        sessionStorage.removeItem('aw_admin_token');
        await refreshAll();
        showToast('Invalid admin token', 'error');
        return;
    }
    showToast('Admin access unlocked', 'success');
}

/* Init */

function init() {
    document.querySelectorAll('.nav-item').forEach(item => {
        item.addEventListener('click', event => {
            event.preventDefault();
            const page = item.dataset.page;
            document.querySelectorAll('.nav-item').forEach(nav => nav.classList.remove('active'));
            item.classList.add('active');
            document.querySelectorAll('.page').forEach(section => section.classList.remove('active'));
            $(`page-${page}`).classList.add('active');
        });
    });

    $('sidebarToggle').addEventListener('click', () => {
        $('sidebar').classList.toggle('collapsed');
    });

    document.querySelectorAll('[data-close-modal]').forEach(button => {
        button.addEventListener('click', () => closeModal(button.dataset.closeModal));
    });
    ['agentModal', 'pipelineModal'].forEach(id => {
        $(id).addEventListener('click', event => {
            if (event.target === $(id)) closeModal(id);
        });
    });
    document.addEventListener('keydown', event => {
        if (event.key === 'Escape') {
            closeModal('agentModal');
            closeModal('pipelineModal');
        }
    });

    $('newAgentBtn').addEventListener('click', () => openAgentModal());
    $('agentForm').addEventListener('submit', saveAgent);
    $('agentGrid').addEventListener('click', event => {
        const button = event.target.closest('button[data-agent-action]');
        if (!button) return;
        const agent = state.agents[Number(button.dataset.index)];
        if (!agent) return;
        const action = button.dataset.agentAction;
        if (action === 'edit') editAgent(agent);
        else if (action === 'instantiate') instantiateAgent(agent);
        else if (action === 'delete') deleteAgent(agent);
    });

    $('newPipelineBtn').addEventListener('click', () => openPipelineModal());
    $('nodeType').addEventListener('change', updateNodeForm);
    $('addNodeBtn').addEventListener('click', addNodeToPipeline);
    $('addEdgeBtn').addEventListener('click', addEdgeToPipeline);
    $('addRouteBtn').addEventListener('click', addConditionalRoute);
    $('savePipelineBtn').addEventListener('click', savePipeline);
    $('pipelineNodeList').addEventListener('click', event => {
        const button = event.target.closest('button[data-remove-node]');
        if (button) removeNodeFromEditor(Number(button.dataset.removeNode));
    });
    $('pipelineEdgeList').addEventListener('click', event => {
        const button = event.target.closest('button[data-remove-edge]');
        if (button) removeEdgeFromEditor(Number(button.dataset.removeEdge));
    });
    $('pipelineRouteList').addEventListener('click', event => {
        const button = event.target.closest('button[data-remove-route]');
        if (button) removeRouteFromEditor(Number(button.dataset.removeRoute));
    });
    $('pipelineGrid').addEventListener('click', event => {
        const button = event.target.closest('button[data-pipeline-action]');
        if (!button || button.disabled) return;
        const pipeline = state.pipelines[Number(button.dataset.index)];
        if (!pipeline) return;
        const action = button.dataset.pipelineAction;
        if (action === 'run') window.location.href = `/execute/${encodeURIComponent(pipeline.name)}`;
        else if (action === 'edit') editPipeline(pipeline);
        else if (action === 'delete') deletePipeline(pipeline);
    });

    $('settingsSaveBtn').addEventListener('click', saveSettings);
    $('adminToggleBtn').addEventListener('click', toggleAdmin);

    refreshAll();
}

if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', init);
} else {
    init();
}
