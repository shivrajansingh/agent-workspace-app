import json
import os
import re
import shutil
import tempfile
import threading
from typing import Any, Dict, List, Optional

from errors import NotFoundError, ValidationError

NAME_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 _-]{0,63}$")


def validate_name(name: Any, kind: str = "Pipeline") -> str:
    if not isinstance(name, str):
        raise ValidationError(f"{kind} name must be a string")
    cleaned = name.strip()
    if not cleaned:
        raise ValidationError(f"{kind} name is required")
    if len(cleaned) > 64 or not NAME_PATTERN.match(cleaned):
        raise ValidationError(
            f"{kind} name must be 1-64 characters, start with a letter or digit, "
            "and use only letters, digits, spaces, hyphens, and underscores"
        )
    return cleaned


def pipeline_slug(name: str) -> str:
    return re.sub(r"\s+", "_", validate_name(name, "Pipeline").lower())


def default_data_dir(project_root: str, is_vercel: Optional[bool] = None) -> str:
    configured = os.getenv("AGENT_WORKSPACE_DATA_DIR", "").strip()
    if configured:
        return os.path.abspath(configured)
    if is_vercel is None:
        is_vercel = bool(os.getenv("VERCEL"))
    if is_vercel:
        return os.path.join(tempfile.gettempdir(), "agent-workspace-data")
    return os.path.join(project_root, ".agent-workspace-data")


def _write_json(path: str, payload: Any) -> None:
    directory = os.path.dirname(path)
    os.makedirs(directory, exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(prefix=".tmp-", suffix=".json", dir=directory)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, indent=2, ensure_ascii=False)
            handle.write("\n")
        os.replace(tmp_path, path)
    except Exception:
        try:
            os.unlink(tmp_path)
        except OSError:
            pass
        raise


def _read_json(path: str) -> Any:
    with open(path, "r", encoding="utf-8") as handle:
        return json.load(handle)


class Storage:
    """JSON-file storage with a writable runtime directory seeded from bundled examples."""

    def __init__(self, base_dir: Optional[str] = None, seed_dir: Optional[str] = None):
        project_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        self.seed_dir = os.path.abspath(seed_dir or os.path.join(project_root, "storage"))
        self.base_dir = os.path.abspath(base_dir or default_data_dir(project_root))
        self.agents_file = os.path.join(self.base_dir, "agents.json")
        self.pipelines_dir = os.path.join(self.base_dir, "pipelines")
        self.lock = threading.RLock()
        os.makedirs(self.pipelines_dir, exist_ok=True)
        self._seed()

    def _seed(self) -> None:
        sentinel = os.path.join(self.base_dir, ".seeded")
        if os.path.exists(sentinel):
            return
        with self.lock:
            if os.path.abspath(self.seed_dir) != os.path.abspath(self.base_dir):
                seed_agents = os.path.join(self.seed_dir, "agents.json")
                if not os.path.exists(self.agents_file) and os.path.isfile(seed_agents):
                    shutil.copyfile(seed_agents, self.agents_file)
                seed_pipelines = os.path.join(self.seed_dir, "pipelines")
                if os.path.isdir(seed_pipelines):
                    for filename in sorted(os.listdir(seed_pipelines)):
                        if not filename.endswith(".json"):
                            continue
                        source = os.path.join(seed_pipelines, filename)
                        target = os.path.join(self.pipelines_dir, filename)
                        if os.path.isfile(source) and not os.path.exists(target):
                            shutil.copyfile(source, target)
            os.makedirs(self.base_dir, exist_ok=True)
            with open(sentinel, "w", encoding="utf-8") as handle:
                handle.write("Seeded example data.\n")

    def load_agents(self) -> List[Dict[str, Any]]:
        with self.lock:
            if not os.path.exists(self.agents_file):
                return []
            data = _read_json(self.agents_file)
            if not isinstance(data, list):
                raise RuntimeError("Agent storage is not a JSON list")
            return data

    def save_agents(self, agents: List[Dict[str, Any]]) -> None:
        with self.lock:
            _write_json(self.agents_file, agents)

    def pipeline_path(self, name: str) -> str:
        slug = pipeline_slug(name)
        path = os.path.abspath(os.path.join(self.pipelines_dir, f"{slug}.json"))
        if os.path.commonpath([self.pipelines_dir, path]) != self.pipelines_dir:
            raise ValidationError("Invalid pipeline name")
        return path

    def load_pipelines(self) -> List[Dict[str, Any]]:
        with self.lock:
            pipelines = []
            if not os.path.isdir(self.pipelines_dir):
                return pipelines
            for filename in sorted(os.listdir(self.pipelines_dir)):
                if not filename.endswith(".json"):
                    continue
                path = os.path.join(self.pipelines_dir, filename)
                data = _read_json(path)
                if isinstance(data, dict):
                    pipelines.append(data)
            pipelines.sort(key=lambda item: str(item.get("name", "")).lower())
            return pipelines

    def save_pipeline(self, pipeline: Dict[str, Any]) -> None:
        with self.lock:
            _write_json(self.pipeline_path(pipeline["name"]), pipeline)

    def delete_pipeline(self, name: str) -> None:
        with self.lock:
            path = self.pipeline_path(name)
            if not os.path.exists(path):
                raise NotFoundError(f"Pipeline '{name}' not found")
            os.remove(path)

    def load_pipeline_by_name(self, name: str) -> Optional[Dict[str, Any]]:
        with self.lock:
            path = self.pipeline_path(name)
            if not os.path.exists(path):
                return None
            data = _read_json(path)
            if not isinstance(data, dict):
                raise RuntimeError("Pipeline storage is not a JSON object")
            return data
