# Agent Workspace

Agent Workspace is a lightweight Flask dashboard for designing, managing, and running multi-agent workflows. It ships with example agents and pipelines that run immediately in **demo mode** without any API keys, and can switch to **live mode** using the [nixagent](https://pypi.org/project/nixagent/) framework with OpenAI, Anthropic, Gemini, or Vertex AI.

## Features

- **Agent registry**: create, edit, instantiate, and delete agents with a system prompt, provider, built-in tool toggle, disabled tools, capabilities, and checkpoint folder.
- **Pipeline builder**: connect agent nodes and safe action nodes, set an entry point, add conditional routes, and cap loops with `max_iterations`.
- **Live execution view**: streamed execution log over Server-Sent Events, per-node progress, expandable output previews, and a JSON result panel.
- **Demo mode**: deterministic local responses with no network calls, so the UI and pipelines work on a fresh clone or a Vercel preview with zero secrets.
- **Live mode**: uses nixagent agents with your configured provider. Provider keys are read from the environment or a local `.env` file.
- **Settings UI**: update the provider, model, base URL, API key, iteration limit, and log level. Existing keys are never returned by the API; only whether they are configured.
- **Security-minded defaults**: debug mode off, loopback binding by default, optional admin token, read-only Vercel deployment by default, Content Security Policy, no inline JavaScript, no arbitrary code execution in pipelines, strict name validation, atomic JSON writes, and generic server error responses.
- **Example data included**: seven default agents and two runnable pipelines.

## Tech stack

| Layer | Technology |
| --- | --- |
| Backend | Python 3.12, Flask 3.1.1, python-dotenv 1.2.2 |
| Agent framework (live mode) | nixagent 1.27 |
| Frontend | Vanilla HTML, CSS, and JavaScript (no build step, no npm dependencies) |
| Storage | JSON files seeded from the bundled `storage/` directory into a writable data directory |
| Tests | Python standard library `unittest` with Flask's test client |
| Hosting | Vercel Python runtime (Flask preset) or any WSGI server |

## Project structure

```text
agent-workspace-app/
├── app.py                       # Flask app factory, routes, settings, access control
├── errors.py                    # Typed errors mapped to API responses
├── requirements.txt
├── vercel.json                  # Vercel function duration and bundle exclusions
├── .env.example                 # Environment variable template (placeholders only)
├── .python-version              # Pins Python 3.12 on Vercel
├── agents/
│   ├── demo.py                  # Deterministic DemoAgent used in demo mode
│   └── registry.py              # Agent validation, CRUD, and instantiation
├── default_agents/
│   └── __init__.py              # Built-in agent definitions
├── pipelines/
│   ├── builder.py               # Pipeline validation, graph compilation, streaming
│   └── __init__.py
├── storage/
│   ├── __init__.py              # JSON storage, seeding, safe pipeline filenames
│   ├── agents.json              # Seed agents
│   └── pipelines/
│       ├── research_brief.json  # Example pipeline
│       └── release_readiness.json
├── templates/
│   ├── index.html               # Dashboard
│   └── execute.html             # Pipeline execution page
├── static/
│   ├── css/style.css
│   ├── css/execute.css
│   ├── js/app.js
│   └── js/execute.js
└── tests/
    └── test_app.py
```

`storage/` contains **seed examples only**. At startup the app copies them into a writable runtime directory:

- Local default: `./.agent-workspace-data/`
- Vercel default: `<system temp>/agent-workspace-data` (on Linux, `/tmp/agent-workspace-data`)

Runtime data includes `agents.json`, `pipelines/`, `checkpoints/`, and a `.seeded` marker. It is gitignored. Delete the runtime directory to reset to the bundled example data.

## Prerequisites

- Python 3.12 or newer (tested with Python 3.12.10)
- pip
- Optional: Node.js 18+ for the JavaScript syntax check (there is no build step)

## Run locally

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
Copy-Item .env.example .env
python app.py
```

macOS/Linux equivalents:

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
cp .env.example .env
python app.py
```

Open <http://127.0.0.1:7860>. With the copied `.env.example`, the app starts in demo mode and needs no API keys.

To use a different port or bind address on Windows PowerShell:

```powershell
$env:PORT = "8000"
$env:HOST = "127.0.0.1"
python app.py
```

### Demo mode vs live mode

- If `DEMO_MODE` is unset, demo mode turns on automatically whenever no provider key (`OPENAI_API_KEY`, `ANTHROPIC_API_KEY`, `GEMINI_API_KEY`, `VERTEX_API_KEY`) is present.
- `DEMO_MODE=1` forces deterministic local responses. No LLM calls are made, no external tools run, and pipeline actions are template-only.
- `DEMO_MODE=0` forces live mode. Each agent must have a configured provider key (its own provider, or the default `PROVIDER`). If a key is missing, the API returns a clear configuration error instead of failing deep inside the provider client.
- `.env.example` ships with `DEMO_MODE=1`, so change it to `0` after adding a key if you want live mode.

## Example data

### Default agents

| Agent | Purpose |
| --- | --- |
| `browser-agent` | Web research notes and data extraction |
| `triage-agent` | Ticket triage, priority suggestions, next steps |
| `documentation-agent` | Structured technical documentation |
| `developer` | Code generation, file operations, risk notes |
| `tester` | Test planning and pass/fail review |
| `vision-agent` | Image analysis |
| `reporter` | Concise reports and summaries |

If the agent list is empty at startup, these defaults are re-created automatically.

### Example pipelines

| Pipeline | Flow |
| --- | --- |
| **Research Brief** | `collect` (browser-agent) -> `header` (action template) -> `write` (reporter) |
| **Release Readiness** | `plan` (developer) -> `verify` (tester) -> `report` (reporter) |

Both run from the dashboard with **Run**, or through the API with an empty initial state. Demo output is clearly labelled as simulated and never calls an external service.

## Tests and checks

```powershell
python -m unittest discover -s tests -v
python -m compileall -q app.py errors.py agents default_agents pipelines storage tests
node --check static/js/app.js
node --check static/js/execute.js
```

The test suite covers seeding, pages and security headers, agent and pipeline CRUD, validation and traversal guards, seed pipeline execution and streaming, conditional routing, loop limits, safe action templates, payload escaping, settings persistence and secret redaction, admin-token protection, live-mode preflight checks, and Vercel read-only/demo behaviour.

## Configuration

Copy `.env.example` to `.env` for local use. Never commit `.env` or real credentials. Values below are placeholder examples only.

| Variable | Required | Example / placeholder | Purpose |
| --- | --- | --- | --- |
| `DEMO_MODE` | No | `1` | `1` = deterministic demo mode, `0` = live mode. Unset = auto-detect from provider keys. |
| `PROVIDER` | No | `openai` | Default provider: `openai`, `anthropic`, `gemini`, or `vertex`. |
| `HOST` | No | `127.0.0.1` | Local bind address for `python app.py`. |
| `PORT` | No | `7860` | Local port for `python app.py`. |
| `FLASK_DEBUG` | No | `0` | Local debug flag. Keep `0` unless debugging on a trusted machine. |
| `AGENT_WORKSPACE_DATA_DIR` | No | `./.agent-workspace-data` | Writable runtime data directory. |
| `ENV_FILE` | No | `./.env` | Optional path to the environment file read/written by Settings. |
| `ADMIN_TOKEN` | No | `replace-with-a-long-random-token` | When set, mutating and execution APIs require this token. |
| `DEMO_ALLOW_WRITES` | No | `0` | On Vercel, set to `1` to allow anonymous edits of ephemeral demo state. |
| `MAX_ITERATIONS` | No | `25` | Runtime default for iteration limits. |
| `LOG_LEVEL` | No | `INFO` | Default log level: `DEBUG`, `INFO`, `WARNING`, `ERROR`, or `CRITICAL`. |
| `OPENAI_API_KEY` | Live mode | `your-openai-api-key` | OpenAI credential. |
| `OPENAI_BASE_URL` | No | `https://api.openai.com/v1` | OpenAI-compatible API base URL. |
| `OPENAI_MODEL` | No | `gpt-4o` | OpenAI model name. |
| `ANTHROPIC_API_KEY` | Live mode | `your-anthropic-api-key` | Anthropic credential. |
| `ANTHROPIC_BASE_URL` | No | `https://api.anthropic.com/v1` | Anthropic API base URL. |
| `ANTHROPIC_MODEL` | No | `claude-3-opus-20240229` | Anthropic model name. |
| `GEMINI_API_KEY` | Live mode | `your-gemini-api-key` | Gemini credential. |
| `GEMINI_BASE_URL` | No | `https://generativelanguage.googleapis.com/v1beta/openai` | Gemini OpenAI-compatible endpoint. |
| `GEMINI_MODEL` | No | `gemini-2.5-flash` | Gemini model name. |
| `VERTEX_API_KEY` | Live mode | `your-vertex-api-key` | Vertex AI credential. |
| `VERTEX_BASE_URL` | No | `https://aiplatform.googleapis.com/v1` | Vertex AI endpoint. |
| `VERTEX_MODEL` | No | `gemini-2.5-flash-lite` | Vertex AI model name. |

### Saving settings from the UI

- Settings writes to the local `ENV_FILE` (default `./.env`), quoting values safely, preserving comments and unrelated keys, and replacing duplicate keys.
- Saved values take effect after an app restart.
- Existing keys are blank in the UI. Leaving a key field blank keeps the stored value.
- Settings are rejected on Vercel because the project filesystem is read-only; configure environment variables in the Vercel dashboard instead.

## Access control

| Environment | Read APIs and pages | Editing (agents/pipelines) | Pipeline runs | Save settings |
| --- | --- | --- | --- | --- |
| Local, no `ADMIN_TOKEN` | Open | Open | Open | Writable |
| Any environment with `ADMIN_TOKEN` | Open | Requires admin token | Requires admin token | Writable locally; read-only on Vercel |
| Vercel, no `ADMIN_TOKEN`, demo mode | Open | Disabled (read-only) | Allowed (demo, no keys, no cost) | Disabled |
| Vercel, no `ADMIN_TOKEN`, `DEMO_ALLOW_WRITES=1` | Open | Open; changes are temporary | Allowed in demo mode | Disabled |
| Vercel, no `ADMIN_TOKEN`, live mode | Open | Disabled | Disabled | Disabled |
| Vercel with `ADMIN_TOKEN` | Open | Requires admin token | Requires admin token | Disabled |

When `ADMIN_TOKEN` is set, send it as `X-Admin-Token: <token>` or `Authorization: Bearer <token>`. In the dashboard, open **Settings -> Admin Access**, enter the token, and select **Unlock**. The token is stored in `sessionStorage` for that browser tab only and cleared when the tab closes or you select **Lock**.

Read endpoints (`GET /api/status`, `/api/agents`, `/api/pipelines`, `/api/settings`) remain public. `/api/settings` exposes only key-configured booleans, never key values.

## API overview

| Method | Path | Notes |
| --- | --- | --- |
| `GET` | `/api/status` | App mode, read-only state, admin and settings capabilities. |
| `GET`, `POST` | `/api/agents` | List or create agents. |
| `GET`, `PUT`, `DELETE` | `/api/agents/<name>` | Read, update/rename, or delete an agent. |
| `POST` | `/api/agents/<name>/instantiate` | Instantiate an agent (demo stand-in or nixagent agent). |
| `GET`, `POST` | `/api/pipelines` | List or create pipelines. |
| `GET`, `PUT`, `DELETE` | `/api/pipelines/<name>` | Read, update/rename, or delete a pipeline. |
| `POST` | `/api/pipelines/<name>/nodes` | Add a node. |
| `DELETE` | `/api/pipelines/<name>/nodes/<node_id>` | Remove a node and its connected edges/routes. |
| `POST`, `DELETE` | `/api/pipelines/<name>/edges` | Add or remove an edge (`from`, `to` JSON). |
| `POST` | `/api/pipelines/<name>/conditional-edges` | Add a conditional route (`from_node`, `condition_name`, `conditions`). |
| `POST` | `/api/pipelines/<name>/entry-point` | Set `node_id` as the entry point. |
| `POST` | `/api/pipelines/<name>/execute` | Run a pipeline; body `{"initial_state": {...}}` is optional. |
| `POST` | `/api/pipelines/<name>/stream` | Run a pipeline and stream Server-Sent Events. |
| `GET`, `POST` | `/api/settings` | Read non-secret settings or persist updates to the local env file. |

Example:

```bash
curl -X POST "http://127.0.0.1:7860/api/pipelines/Research%20Brief/execute" \
  -H "Content-Type: application/json" \
  -d '{"initial_state": {}}'
```

Errors use `{"error": "message"}` with status `400` (validation), `401` (missing/invalid admin token), `403` (read-only or forbidden), `404` (not found), `409` (duplicate), `500` (execution failed, for example `max_iterations` exceeded), or `503` (missing provider key or missing nixagent).

## Pipeline model

A pipeline is stored as JSON:

```json
{
  "name": "Sample Flow",
  "description": "Collect a value, then summarize it.",
  "nodes": [
    {"id": "collect", "type": "action", "output_key": "collect", "value_template": "topic: {topic}"},
    {"id": "write", "type": "agent", "agent_name": "reporter", "prompt_template": "Summarize: {collect}"}
  ],
  "edges": [{"from": "collect", "to": "write"}],
  "conditional_edges": [],
  "entry_point": "collect",
  "max_iterations": 10
}
```

- **Agent nodes** run the named agent. The agent's string result is stored in state under the node ID, so later nodes can reference it with `{node_id}`.
- **Action nodes** are safe state updates, not Python. `value_template` is rendered with state values and stored under `output_key` (defaults to the node ID). Arbitrary Python `action_code` execution was intentionally removed.
- **Templates** use `{state_name}`. Only simple state names are accepted (letters, digits, underscores, hyphens; starting with a letter or underscore). Attribute and index expressions such as `{x.__class__}` are rejected. Missing values produce a clear execution error.
- **Edges** are unconditional transitions. Each node may have at most one outgoing edge or one conditional route, not both.
- **Conditional routes** have a `from` node and an ordered `conditions` list. Each rule is either a comparison or a default:
  - `{"field": "classify", "value": "urgent", "target": "escalate"}` matches when the state value equals `value` (string comparison also works for numbers/booleans).
  - `{"field": "notes", "contains": "blocked", "target": "review"}` matches a substring.
  - `{"default": true, "target": "standard"}` is the fallback.
  - Dotted fields such as `review.verdict` read nested JSON objects.
  - A target may be a node ID or `END`.
- **Iteration limit**: `max_iterations` (1-1000) caps how many node executions a run may perform, protecting against cycles. Exceeding it stops the run with a descriptive `pipeline_error`.
- **Entry point**: defaults to the first node when left blank.

The dashboard exposes node/edge editing and a compact conditional-route builder. The full conditional schema is also available through the API.

## Security notes

- `python app.py` binds to `127.0.0.1` and runs with debug off unless `FLASK_DEBUG=1` is explicitly set. Do not expose a local instance to an untrusted network without `ADMIN_TOKEN` and a reverse proxy or firewall.
- No arbitrary Python is executed by pipeline actions. Agent custom Python tools cannot be supplied through the JSON API or UI; configure them in code if needed.
- Agent names, pipeline names, node IDs, output keys, checkpoint folders, and conditional fields are validated. Pipeline filenames are derived from validated names and checked against path traversal.
- Checkpoints are written under `<data_dir>/checkpoints/`; custom checkpoint fields accept only a relative folder name.
- Request bodies are limited to 1 MiB. Unexpected errors return a generic message; details go to server logs only.
- A Content Security Policy with `script-src 'self'` is sent with every response. All scripts are external files; there are no inline event handlers.
- Live mode gives nixagent agents whatever built-in tools are enabled (file and shell capabilities). Use `disabled_tools` and a restricted API key, and do not run untrusted prompts with live tools enabled.
- This is a single-admin dashboard, not a multi-tenant platform. It has no user accounts, audit log, or per-user isolation.

## Deploy on Vercel

Vercel detects Flask automatically from `requirements.txt` and `app.py`; no custom build command or output directory is needed.

1. Push this directory to a Git repository.
2. In Vercel, choose **Add New -> Project** and import the repository.
3. Keep the **Root Directory** at the repository root. Confirm **Framework Preset: Flask** and leave build and output settings empty.
4. No environment variables are required for the default demo deployment. Optionally add any of the variables below.
5. Deploy. The first deployment goes to production.

| Setting | Value |
| --- | --- |
| Framework preset | Flask (auto-detected) |
| Entrypoint | `app.py`, exporting `app` |
| Python version | 3.12 (from `.python-version`) |
| Build command | None / default |
| Output directory | None / default |
| Install command | Default `pip install -r requirements.txt` |
| Function config | `vercel.json`: `maxDuration` 60 seconds, excludes tests and caches |

Optional Vercel environment variables (names only; no secrets are required for demo mode):

- `DEMO_MODE` (omit or `1` for demo; `0` plus a provider key for live mode)
- `ADMIN_TOKEN` (recommended if you enable writes or live mode)
- `DEMO_ALLOW_WRITES` (set `1` only if you want visitors to edit temporary demo data anonymously)
- Any provider pair from the configuration table, for example `OPENAI_API_KEY` with `OPENAI_MODEL`, or `ANTHROPIC_API_KEY`, `GEMINI_API_KEY`, or `VERTEX_API_KEY`

### Vercel behaviour and limits

- Without `ADMIN_TOKEN`, the Vercel deployment is **read-only by default**: visitors can browse agents/pipelines and run the bundled demo pipelines, but cannot create, edit, or delete data.
- Runtime data is written to the system temp directory, because the deployment filesystem is read-only. It is seeded from `storage/` on cold start. Edits are **not persistent or shared** across cold starts or function instances.
- Settings cannot be saved from the UI on Vercel. Manage configuration with Vercel environment variables and redeploy or restart as needed.
- Pipeline execution streams over Server-Sent Events. The function is configured for up to 60 seconds.
- Demo mode needs no secrets and makes no external network calls. Live mode requires provider credentials; an admin token is strongly recommended because runs can consume provider quota.
- The function bundle includes nixagent and its dependencies (roughly 250 MB uncompressed in local testing, within Vercel's documented 500 MB standard bundle limit). Cold starts may take a few seconds; if you need a smaller or faster demo, remove `nixagent` from `requirements.txt` only if you do not need live mode, and adjust the lazy import error path accordingly.
- The project was not deployed during preparation. Deployment and domain setup are left to the repository owner.

## Limitations

- JSON-file storage is intended for local use and demos, not concurrent production workloads. On Vercel, state is ephemeral.
- No database, user accounts, role-based access control, scheduled runs, or queueing.
- Action nodes support templated state updates only; they do not execute arbitrary Python.
- Custom callable tools cannot be added through the dashboard. Agent configuration exposes prompts, provider, built-in tool settings, capabilities, and checkpoint folder.
- Each pipeline node has at most one outgoing edge or one conditional route.
- Live provider calls were not exercised during verification because no provider key was used. Demo mode, configuration errors, and fake-key agent instantiation were verified.
- The pipeline graph is compiled with nixagent's `AgentGraph`; pipeline validation, iteration caps, streaming, and conditional routing are implemented in this app.

## License and attribution

No license file was included with the source material for this application. Add a `LICENSE` that matches your distribution plans before publishing the repository publicly.

Third-party dependencies keep their own licenses:

- **nixagent** - MIT license; agent runtime and graph execution.
- **Flask** - BSD-3-Clause license; web framework.
- **python-dotenv** - BSD-3-Clause license; `.env` loading.
- Provider model names and API endpoints are configured by the user and remain subject to their respective providers' terms.
