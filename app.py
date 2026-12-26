import hashlib
import hmac
import json
import os
import re
import tempfile
from functools import wraps
from typing import Any, Dict
from urllib.parse import urlparse

from dotenv import load_dotenv
from flask import Flask, Response, abort, jsonify, render_template, request, stream_with_context
from werkzeug.exceptions import HTTPException

from agents.registry import AgentRegistry
from errors import AuthError, ForbiddenError, NotFoundError, ValidationError, WorkspaceError
from pipelines.builder import PipelineBuilder
from storage import Storage, default_data_dir

APP_NAME = "Agent Workspace"
APP_VERSION = "1.0.0"

PROVIDERS = {
    "openai": {
        "key_env": "OPENAI_API_KEY",
        "model_env": "OPENAI_MODEL",
        "model_default": "gpt-4o",
        "base_env": "OPENAI_BASE_URL",
        "base_default": "https://api.openai.com/v1",
    },
    "anthropic": {
        "key_env": "ANTHROPIC_API_KEY",
        "model_env": "ANTHROPIC_MODEL",
        "model_default": "claude-3-opus-20240229",
        "base_env": "ANTHROPIC_BASE_URL",
        "base_default": "https://api.anthropic.com/v1",
    },
    "gemini": {
        "key_env": "GEMINI_API_KEY",
        "model_env": "GEMINI_MODEL",
        "model_default": "gemini-2.5-flash",
        "base_env": "GEMINI_BASE_URL",
        "base_default": "https://generativelanguage.googleapis.com/v1beta/openai",
    },
    "vertex": {
        "key_env": "VERTEX_API_KEY",
        "model_env": "VERTEX_MODEL",
        "model_default": "gemini-2.5-flash-lite",
        "base_env": "VERTEX_BASE_URL",
        "base_default": "https://aiplatform.googleapis.com/v1",
    },
}
LOG_LEVELS = ("DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL")
AGENT_FIELDS = (
    "name",
    "system_prompt",
    "provider",
    "use_builtin_tools",
    "disabled_tools",
    "capabilities",
    "checkpoint_dir",
)
ENV_LINE_PATTERN = re.compile(r"^\s*([A-Za-z_][A-Za-z0-9_]*)\s*=")
ENV_KEY_PATTERN = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def _env_flag(name: str, default: bool = False) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in ("1", "true", "yes", "on")


def _has_any_provider_key() -> bool:
    return any(os.getenv(cfg["key_env"], "").strip() for cfg in PROVIDERS.values())


def _tokens_match(supplied: str, expected: str) -> bool:
    if not supplied or not expected:
        return False
    left = hashlib.sha256(supplied.encode("utf-8")).digest()
    right = hashlib.sha256(expected.encode("utf-8")).digest()
    return hmac.compare_digest(left, right)


def _quote_env_value(value: str) -> str:
    return json.dumps(str(value), ensure_ascii=False)


def _update_env_file(env_path: str, updates: Dict[str, str]) -> None:
    for key in updates:
        if not ENV_KEY_PATTERN.match(key):
            raise ValidationError(f"Invalid environment variable name '{key}'")
    existing_lines = []
    if os.path.isfile(env_path):
        with open(env_path, "r", encoding="utf-8") as handle:
            existing_lines = handle.read().splitlines()

    output = []
    seen = set()
    for line in existing_lines:
        match = ENV_LINE_PATTERN.match(line)
        key = match.group(1) if match else None
        if key in updates:
            if key in seen:
                continue
            output.append(f"{key}={_quote_env_value(updates[key])}")
            seen.add(key)
        else:
            output.append(line)
    for key, value in updates.items():
        if key not in seen:
            output.append(f"{key}={_quote_env_value(value)}")

    directory = os.path.dirname(os.path.abspath(env_path))
    os.makedirs(directory, exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(prefix=".env-", dir=directory)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.write("\n".join(output).rstrip("\n") + "\n")
        try:
            os.chmod(tmp_path, 0o600)
        except OSError:
            pass
        os.replace(tmp_path, env_path)
    except Exception:
        try:
            os.unlink(tmp_path)
        except OSError:
            pass
        raise


def _validate_base_url(value: Any, label: str) -> str:
    if not isinstance(value, str):
        raise ValidationError(f"{label} must be a string")
    cleaned = value.strip()
    if not cleaned or len(cleaned) > 500 or any(ch.isspace() or ord(ch) < 32 for ch in cleaned):
        raise ValidationError(f"{label} must be a valid http(s) URL")
    parsed = urlparse(cleaned)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise ValidationError(f"{label} must be a valid http(s) URL")
    if parsed.username or parsed.password:
        raise ValidationError(f"{label} must not contain embedded credentials")
    return cleaned


def _build_env_updates(data: Dict[str, Any]) -> Dict[str, str]:
    updates: Dict[str, str] = {}
    provider = data.get("provider")
    if provider not in (None, ""):
        if not isinstance(provider, str) or provider.strip().lower() not in PROVIDERS:
            raise ValidationError(f"provider must be one of: {', '.join(PROVIDERS)}")
        updates["PROVIDER"] = provider.strip().lower()

    for name, cfg in PROVIDERS.items():
        key_field = f"{name}_api_key"
        key_value = data.get(key_field)
        if key_value not in (None, ""):
            if not isinstance(key_value, str):
                raise ValidationError(f"{name} API key must be a string")
            if len(key_value) > 4096 or "\n" in key_value or "\r" in key_value:
                raise ValidationError(f"{name} API key is invalid")
            key_value = key_value.strip()
            if key_value:
                updates[cfg["key_env"]] = key_value

        model_field = f"{name}_model"
        model_value = data.get(model_field)
        if model_value not in (None, ""):
            if not isinstance(model_value, str):
                raise ValidationError(f"{name} model must be a string")
            model_value = model_value.strip()
            if not re.match(r"^[A-Za-z0-9._:@/-]{1,120}$", model_value):
                raise ValidationError(f"{name} model name is invalid")
            updates[cfg["model_env"]] = model_value

        url_field = f"{name}_base_url"
        url_value = data.get(url_field)
        if url_value not in (None, ""):
            updates[cfg["base_env"]] = _validate_base_url(url_value, f"{name} base URL")

    max_iterations = data.get("max_iterations")
    if max_iterations not in (None, ""):
        if isinstance(max_iterations, bool):
            raise ValidationError("max_iterations must be an integer between 1 and 1000")
        try:
            parsed_iterations = int(str(max_iterations).strip())
        except ValueError as exc:
            raise ValidationError("max_iterations must be an integer between 1 and 1000") from exc
        if not 1 <= parsed_iterations <= 1000:
            raise ValidationError("max_iterations must be an integer between 1 and 1000")
        updates["MAX_ITERATIONS"] = str(parsed_iterations)

    log_level = data.get("log_level")
    if log_level not in (None, ""):
        if not isinstance(log_level, str) or log_level.strip().upper() not in LOG_LEVELS:
            raise ValidationError(f"log_level must be one of: {', '.join(LOG_LEVELS)}")
        updates["LOG_LEVEL"] = log_level.strip().upper()
    return updates


def create_app(config: Dict[str, Any] = None) -> Flask:
    config = dict(config or {})
    project_root = os.path.dirname(os.path.abspath(__file__))
    env_file = config.get("ENV_FILE") or os.getenv("ENV_FILE") or os.path.join(project_root, ".env")
    if os.path.isfile(env_file):
        load_dotenv(env_file, override=False)

    is_vercel = bool(config["IS_VERCEL"]) if "IS_VERCEL" in config else bool(os.getenv("VERCEL"))
    if "DEMO_MODE" in config:
        demo_mode = bool(config["DEMO_MODE"])
    elif os.getenv("DEMO_MODE") is not None:
        demo_mode = _env_flag("DEMO_MODE")
    else:
        demo_mode = not _has_any_provider_key()
    admin_token = str(
        config["ADMIN_TOKEN"] if "ADMIN_TOKEN" in config else os.getenv("ADMIN_TOKEN", "")
    ).strip()
    if "ALLOW_DEMO_WRITES" in config:
        allow_demo_writes = bool(config["ALLOW_DEMO_WRITES"])
    else:
        allow_demo_writes = _env_flag("DEMO_ALLOW_WRITES", False)
    data_dir = config.get("DATA_DIR") or default_data_dir(project_root, is_vercel)
    seed_dir = config.get("SEED_DIR") or os.path.join(project_root, "storage")
    storage = config.get("STORAGE") or Storage(base_dir=data_dir, seed_dir=seed_dir)
    registry = AgentRegistry(
        storage,
        demo_mode=demo_mode,
        checkpoint_root=os.path.join(storage.base_dir, "checkpoints"),
    )
    builder = PipelineBuilder(storage, registry)

    app = Flask(__name__)
    app.config["MAX_CONTENT_LENGTH"] = 1024 * 1024
    app.json.sort_keys = False
    app.extensions["workspace"] = {
        "storage": storage,
        "registry": registry,
        "builder": builder,
        "demo_mode": demo_mode,
        "is_vercel": is_vercel,
        "env_file": env_file,
    }

    def is_admin_request() -> bool:
        if not admin_token:
            return True
        supplied = request.headers.get("X-Admin-Token", "")
        if not supplied:
            authorization = request.headers.get("Authorization", "")
            if authorization.lower().startswith("bearer "):
                supplied = authorization[7:].strip()
        return _tokens_match(supplied.strip(), admin_token)

    def mutations_allowed() -> bool:
        if admin_token:
            return is_admin_request()
        if is_vercel and not allow_demo_writes:
            return False
        return True

    def execution_allowed() -> bool:
        if admin_token:
            return is_admin_request()
        if is_vercel and not demo_mode and not allow_demo_writes:
            return False
        return True

    def require_editor() -> None:
        if admin_token and not is_admin_request():
            raise AuthError("A valid admin token is required.")
        if not mutations_allowed():
            raise ForbiddenError(
                "This deployment is read-only. Set DEMO_ALLOW_WRITES=1 or configure ADMIN_TOKEN to enable editing."
            )

    def require_runner() -> None:
        if admin_token and not is_admin_request():
            raise AuthError("A valid admin token is required.")
        if not execution_allowed():
            raise ForbiddenError(
                "Live pipeline execution is locked on this deployment. Configure ADMIN_TOKEN to allow it."
            )

    def editor_required(view):
        @wraps(view)
        def wrapper(*args, **kwargs):
            require_editor()
            return view(*args, **kwargs)

        return wrapper

    def runner_required(view):
        @wraps(view)
        def wrapper(*args, **kwargs):
            require_runner()
            return view(*args, **kwargs)

        return wrapper

    def json_body(required: bool = True) -> Dict[str, Any]:
        data = request.get_json(silent=True)
        if data is None:
            if required:
                raise ValidationError("Request body must be a JSON object")
            return {}
        if not isinstance(data, dict):
            raise ValidationError("Request body must be a JSON object")
        return data

    def status_payload() -> Dict[str, Any]:
        can_edit = mutations_allowed()
        return {
            "app_name": APP_NAME,
            "version": APP_VERSION,
            "mode": "demo" if demo_mode else "live",
            "demo_mode": demo_mode,
            "read_only": not can_edit,
            "can_edit": can_edit,
            "can_execute": execution_allowed(),
            "admin_required": bool(admin_token),
            "admin_authorized": is_admin_request() if admin_token else True,
            "can_persist_settings": not is_vercel,
        }

    def settings_payload() -> Dict[str, Any]:
        provider = (os.getenv("PROVIDER") or "openai").strip().lower()
        payload: Dict[str, Any] = {
            "provider": provider if provider in PROVIDERS else "openai",
            "max_iterations": os.getenv("MAX_ITERATIONS", "25"),
            "log_level": os.getenv("LOG_LEVEL", "INFO").upper(),
        }
        for name, cfg in PROVIDERS.items():
            payload[f"{name}_api_key_set"] = bool(os.getenv(cfg["key_env"], "").strip())
            payload[f"{name}_model"] = os.getenv(cfg["model_env"], cfg["model_default"])
            payload[f"{name}_base_url"] = os.getenv(cfg["base_env"], cfg["base_default"])
        return payload

    @app.after_request
    def add_security_headers(response: Response) -> Response:
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "no-referrer")
        response.headers.setdefault("Permissions-Policy", "geolocation=(), microphone=(), camera=()")
        response.headers.setdefault(
            "Content-Security-Policy",
            "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
            "img-src 'self' data:; connect-src 'self'; font-src 'self'; object-src 'none'; "
            "base-uri 'self'; form-action 'self'; frame-ancestors 'none'",
        )
        if request.path.startswith("/api/"):
            response.headers.setdefault("Cache-Control", "no-store")
        return response

    @app.errorhandler(WorkspaceError)
    def handle_workspace_error(error: WorkspaceError):
        if request.path.startswith("/api/"):
            return jsonify({"error": error.message}), error.status
        return error.message, error.status

    @app.errorhandler(HTTPException)
    def handle_http_error(error: HTTPException):
        if request.path.startswith("/api/"):
            return jsonify({"error": error.description or error.name}), error.code or 500
        return error.get_response()

    @app.errorhandler(Exception)
    def handle_unexpected_error(error: Exception):
        if isinstance(error, HTTPException):
            return handle_http_error(error)
        app.logger.exception("Unhandled error while processing %s", request.path)
        if request.path.startswith("/api/"):
            return jsonify({"error": "An internal error occurred."}), 500
        return "An internal error occurred.", 500

    @app.route("/")
    def index():
        return render_template("index.html", app_name=APP_NAME, app_version=APP_VERSION)

    @app.route("/execute/<name>")
    def execute_page(name):
        try:
            pipeline = builder.get_pipeline(name)
        except WorkspaceError:
            pipeline = None
        if not pipeline:
            abort(404, description=f"Pipeline '{name}' not found")
        payload = {"name": name, "pipeline": pipeline}
        return render_template("execute.html", pipeline_name=name, payload=payload, app_name=APP_NAME)

    @app.route("/api/status", methods=["GET"])
    def get_status():
        return jsonify(status_payload())

    @app.route("/api/agents", methods=["GET"])
    def list_agents():
        return jsonify(registry.list_agents())

    @app.route("/api/agents", methods=["POST"])
    @editor_required
    def create_agent():
        data = json_body()
        if not data.get("name"):
            raise ValidationError("Agent name is required")
        config = {key: data[key] for key in AGENT_FIELDS if key in data}
        record = registry.create_agent(config)
        return jsonify(record), 201

    @app.route("/api/agents/<name>", methods=["GET"])
    def get_agent(name):
        agent = registry.get_agent(name)
        if not agent:
            raise NotFoundError(f"Agent '{name}' not found")
        return jsonify(agent)

    @app.route("/api/agents/<name>", methods=["PUT"])
    @editor_required
    def update_agent(name):
        data = json_body()
        updates = {key: data[key] for key in AGENT_FIELDS if key in data}
        return jsonify(registry.update_agent(name, updates))

    @app.route("/api/agents/<name>", methods=["DELETE"])
    @editor_required
    def delete_agent(name):
        registry.delete_agent(name)
        return jsonify({"message": f"Agent '{name}' deleted"})

    @app.route("/api/agents/<name>/instantiate", methods=["POST"])
    @editor_required
    def instantiate_agent(name):
        registry.instantiate_agent(name)
        return jsonify({
            "message": f"Agent '{name}' instantiated successfully",
            "mode": "demo" if demo_mode else "live",
        })

    @app.route("/api/pipelines", methods=["GET"])
    def list_pipelines():
        return jsonify(builder.list_pipelines())

    @app.route("/api/pipelines", methods=["POST"])
    @editor_required
    def create_pipeline():
        data = json_body()
        if not data.get("name"):
            raise ValidationError("Pipeline name is required")
        max_iterations = data.get("max_iterations")
        if max_iterations in (None, ""):
            max_iterations = os.getenv("MAX_ITERATIONS", 50)
        config = {
            "name": data["name"],
            "description": data.get("description", ""),
            "nodes": data.get("nodes", []),
            "edges": data.get("edges", []),
            "conditional_edges": data.get("conditional_edges", []),
            "entry_point": data.get("entry_point", ""),
            "max_iterations": max_iterations,
        }
        return jsonify(builder.create_pipeline(config)), 201

    @app.route("/api/pipelines/<name>", methods=["GET"])
    def get_pipeline(name):
        pipeline = builder.get_pipeline(name)
        if not pipeline:
            raise NotFoundError(f"Pipeline '{name}' not found")
        return jsonify(pipeline)

    @app.route("/api/pipelines/<name>", methods=["PUT"])
    @editor_required
    def update_pipeline(name):
        data = json_body()
        return jsonify(builder.update_pipeline(name, data))

    @app.route("/api/pipelines/<name>", methods=["DELETE"])
    @editor_required
    def delete_pipeline(name):
        builder.delete_pipeline(name)
        return jsonify({"message": f"Pipeline '{name}' deleted"})

    @app.route("/api/pipelines/<name>/nodes", methods=["POST"])
    @editor_required
    def add_node(name):
        data = json_body()
        if not data.get("id"):
            raise ValidationError("Node ID is required")
        return jsonify(builder.add_node(name, data))

    @app.route("/api/pipelines/<name>/nodes/<node_id>", methods=["DELETE"])
    @editor_required
    def remove_node(name, node_id):
        return jsonify(builder.remove_node(name, node_id))

    @app.route("/api/pipelines/<name>/edges", methods=["POST"])
    @editor_required
    def add_edge(name):
        data = json_body()
        if not data.get("from") or not data.get("to"):
            raise ValidationError("From and To node IDs are required")
        return jsonify(builder.add_edge(name, data["from"], data["to"]))

    @app.route("/api/pipelines/<name>/edges", methods=["DELETE"])
    @editor_required
    def remove_edge(name):
        data = json_body()
        if not data.get("from") or not data.get("to"):
            raise ValidationError("From and To node IDs are required")
        return jsonify(builder.remove_edge(name, data["from"], data["to"]))

    @app.route("/api/pipelines/<name>/entry-point", methods=["POST"])
    @editor_required
    def set_entry_point(name):
        data = json_body()
        if not data.get("node_id"):
            raise ValidationError("Node ID is required")
        return jsonify(builder.set_entry_point(name, data["node_id"]))

    @app.route("/api/pipelines/<name>/conditional-edges", methods=["POST"])
    @editor_required
    def add_conditional_edge(name):
        data = json_body()
        if not data.get("from_node") or not data.get("condition_name"):
            raise ValidationError("from_node and condition_name are required")
        return jsonify(
            builder.add_conditional_edge(
                name,
                data["from_node"],
                data["condition_name"],
                data.get("conditions", []),
            )
        )

    @app.route("/api/pipelines/<name>/execute", methods=["POST"])
    @runner_required
    def execute_pipeline(name):
        data = json_body(required=False)
        result = builder.execute_pipeline(name, data.get("initial_state", {}))
        return jsonify({"result": result})

    @app.route("/api/pipelines/<name>/stream", methods=["POST"])
    @runner_required
    def stream_pipeline(name):
        data = json_body(required=False)
        initial_state = data.get("initial_state", {})
        if initial_state is not None and not isinstance(initial_state, dict):
            raise ValidationError("initial_state must be a JSON object")
        pipeline = builder.get_pipeline(name)
        if not pipeline:
            raise NotFoundError(f"Pipeline '{name}' not found")
        if not pipeline.get("nodes"):
            raise ValidationError(f"Pipeline '{name}' has no nodes to execute")
        return Response(
            stream_with_context(builder.execute_pipeline_streaming(name, initial_state)),
            mimetype="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "X-Accel-Buffering": "no",
            },
        )

    @app.route("/api/settings", methods=["GET"])
    def get_settings():
        return jsonify(settings_payload())

    @app.route("/api/settings", methods=["POST"])
    @editor_required
    def save_settings():
        if is_vercel:
            raise ForbiddenError(
                "Settings cannot be persisted on Vercel. Configure environment variables in the project dashboard."
            )
        data = json_body()
        updates = _build_env_updates(data)
        if not updates:
            return jsonify({"message": "No changes to save."})
        try:
            _update_env_file(env_file, updates)
        except OSError:
            app.logger.exception("Could not write environment file")
            raise WorkspaceError("Could not write the settings file.", 500)
        return jsonify({"message": "Settings saved. Restart the app to apply changes."})

    return app


app = create_app()


if __name__ == "__main__":
    host = os.getenv("HOST", "127.0.0.1")
    port = int(os.getenv("PORT", "7860"))
    debug = _env_flag("FLASK_DEBUG", False)
    app.run(host=host, port=port, debug=debug)
