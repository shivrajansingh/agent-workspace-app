import hashlib
import os
import re
from typing import Any, Dict, List, Optional

from dotenv import load_dotenv

from agents.demo import DemoAgent
from default_agents import DEFAULT_AGENTS
from errors import ConfigurationError, ConflictError, NotFoundError, ValidationError
from storage import NAME_PATTERN, Storage, validate_name

load_dotenv()

ALLOWED_PROVIDERS = ("openai", "anthropic", "gemini", "vertex")
PROVIDER_KEY_ENV = {
    "openai": "OPENAI_API_KEY",
    "anthropic": "ANTHROPIC_API_KEY",
    "gemini": "GEMINI_API_KEY",
    "vertex": "VERTEX_API_KEY",
}
AGENT_TEXT_FIELDS = ("system_prompt", "capabilities")


def validate_agent_name(name: Any) -> str:
    return validate_name(name, "Agent")


def _validate_provider(value: Any) -> Optional[str]:
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValidationError("Provider must be a string")
    cleaned = value.strip().lower()
    if not cleaned:
        return None
    if cleaned not in ALLOWED_PROVIDERS:
        raise ValidationError(f"Unsupported provider. Choose one of: {', '.join(ALLOWED_PROVIDERS)}")
    return cleaned


def _validate_disabled_tools(value: Any) -> List[str]:
    if value is None:
        return []
    if not isinstance(value, list) or len(value) > 100:
        raise ValidationError("disabled_tools must be a list of tool names")
    tools = []
    for item in value:
        if not isinstance(item, str) or not item.strip() or len(item) > 80:
            raise ValidationError("Each disabled tool must be a non-empty string")
        tools.append(item.strip())
    return tools


def _validate_checkpoint_subdir(value: Any) -> str:
    if value is None:
        return ""
    if not isinstance(value, str):
        raise ValidationError("checkpoint_dir must be a string")
    cleaned = value.strip()
    if not cleaned:
        return ""
    if len(cleaned) > 64 or not NAME_PATTERN.match(cleaned):
        raise ValidationError(
            "checkpoint_dir must be a relative name using letters, digits, spaces, hyphens, or underscores"
        )
    return cleaned


class AgentRegistry:
    def __init__(
        self,
        storage: Optional[Storage] = None,
        demo_mode: bool = True,
        checkpoint_root: Optional[str] = None,
    ):
        self.storage = storage or Storage()
        self.demo_mode = bool(demo_mode)
        self.checkpoint_root = os.path.abspath(
            checkpoint_root or os.path.join(self.storage.base_dir, "checkpoints")
        )
        self._instances: Dict[str, Any] = {}
        if not self.storage.load_agents():
            for default in DEFAULT_AGENTS:
                self._create_agent_record(default)

    def _build_record(self, config: Dict[str, Any], name: Optional[str] = None) -> Dict[str, Any]:
        record_name = validate_agent_name(name if name is not None else config.get("name"))
        system_prompt = config.get("system_prompt", "")
        capabilities = config.get("capabilities", "")
        if not isinstance(system_prompt, str) or len(system_prompt) > 20000:
            raise ValidationError("system_prompt must be a string of at most 20,000 characters")
        if not isinstance(capabilities, str) or len(capabilities) > 300:
            raise ValidationError("capabilities must be a string of at most 300 characters")
        use_builtin_tools = config.get("use_builtin_tools", True)
        if not isinstance(use_builtin_tools, bool):
            raise ValidationError("use_builtin_tools must be a boolean")
        return {
            "name": record_name,
            "system_prompt": system_prompt,
            "provider": _validate_provider(config.get("provider")),
            "use_builtin_tools": use_builtin_tools,
            "disabled_tools": _validate_disabled_tools(config.get("disabled_tools", [])),
            "capabilities": capabilities,
            "checkpoint_dir": _validate_checkpoint_subdir(config.get("checkpoint_dir", "")),
        }

    def _create_agent_record(self, config: Dict[str, Any]) -> Dict[str, Any]:
        with self.storage.lock:
            agents = self.storage.load_agents()
            record = self._build_record(config)
            agents.append(record)
            self.storage.save_agents(agents)
            return record

    def create_agent(self, config: Dict[str, Any]) -> Dict[str, Any]:
        with self.storage.lock:
            name = validate_agent_name(config.get("name"))
            if self.get_agent(name):
                raise ConflictError(f"Agent '{name}' already exists")
            record = self._build_record(config, name)
            agents = self.storage.load_agents()
            agents.append(record)
            self.storage.save_agents(agents)
            return record

    def get_agent(self, name: str) -> Optional[Dict[str, Any]]:
        for agent in self.storage.load_agents():
            if agent.get("name") == name:
                return agent
        return None

    def list_agents(self) -> List[Dict[str, Any]]:
        return self.storage.load_agents()

    def update_agent(self, name: str, updates: Dict[str, Any]) -> Dict[str, Any]:
        with self.storage.lock:
            agents = self.storage.load_agents()
            index = next((i for i, agent in enumerate(agents) if agent.get("name") == name), None)
            if index is None:
                raise NotFoundError(f"Agent '{name}' not found")
            existing = agents[index]
            new_name = validate_agent_name(updates.get("name", name))
            if new_name != name and self.get_agent(new_name):
                raise ConflictError(f"Agent '{new_name}' already exists")
            merged = dict(existing)
            for field in AGENT_TEXT_FIELDS + ("provider", "use_builtin_tools", "disabled_tools", "checkpoint_dir"):
                if field in updates:
                    merged[field] = updates[field]
            record = self._build_record(merged, new_name)
            agents[index] = record
            self.storage.save_agents(agents)
            self._instances.pop(name, None)
            self._instances.pop(new_name, None)
            return record

    def delete_agent(self, name: str) -> None:
        with self.storage.lock:
            agents = self.storage.load_agents()
            remaining = [agent for agent in agents if agent.get("name") != name]
            if len(remaining) == len(agents):
                raise NotFoundError(f"Agent '{name}' not found")
            self.storage.save_agents(remaining)
            self._instances.pop(name, None)

    def _resolve_checkpoint_dir(self, name: str, requested_subdir: str) -> str:
        os.makedirs(self.checkpoint_root, exist_ok=True)
        if requested_subdir:
            path = os.path.abspath(os.path.join(self.checkpoint_root, requested_subdir))
        else:
            slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-") or "agent"
            digest = hashlib.sha1(name.encode("utf-8")).hexdigest()[:8]
            path = os.path.abspath(os.path.join(self.checkpoint_root, f"{slug}-{digest}"))
        if os.path.commonpath([self.checkpoint_root, path]) != self.checkpoint_root or path == self.checkpoint_root:
            raise ValidationError("Invalid checkpoint directory")
        return path

    def instantiate_agent(self, name: str) -> Any:
        if name in self._instances:
            return self._instances[name]
        config = self.get_agent(name)
        if not config:
            raise NotFoundError(f"Agent '{name}' not found")

        if self.demo_mode:
            agent: Any = DemoAgent(
                name=config["name"],
                system_prompt=config.get("system_prompt", ""),
                capabilities=config.get("capabilities", ""),
            )
            self._instances[name] = agent
            return agent

        provider = (config.get("provider") or os.getenv("PROVIDER", "openai")).strip().lower()
        if provider not in ALLOWED_PROVIDERS:
            raise ConfigurationError(f"Unsupported provider '{provider}'")
        if not os.getenv(PROVIDER_KEY_ENV[provider], "").strip():
            raise ConfigurationError(
                f"No API key is configured for provider '{provider}'. "
                "Add one in Settings or the environment, or enable DEMO_MODE=1."
            )

        try:
            from nixagent import Agent
        except ImportError as exc:
            raise ConfigurationError(
                "nixagent is not installed. Install dependencies with 'pip install -r requirements.txt'."
            ) from exc

        checkpoint_dir = self._resolve_checkpoint_dir(
            config["name"], config.get("checkpoint_dir", "")
        )
        os.makedirs(checkpoint_dir, exist_ok=True)
        agent = Agent(
            name=config["name"],
            system_prompt=config.get("system_prompt", ""),
            provider=provider,
            use_builtin_tools=config.get("use_builtin_tools", True),
            disabled_tools=config.get("disabled_tools", []),
            checkpoint_dir=checkpoint_dir,
        )
        self._instances[name] = agent
        return agent

    def release_agent(self, name: str) -> None:
        self._instances.pop(name, None)

    def get_table_data(self) -> List[List[str]]:
        rows = []
        for agent in self.list_agents():
            tools = "builtin" if agent.get("use_builtin_tools", True) else "none"
            disabled = agent.get("disabled_tools", [])
            if disabled:
                tools += f" (-{','.join(disabled)})"
            rows.append([
                agent["name"],
                agent.get("provider") or "default",
                tools,
            ])
        return rows
