import json
import logging
import queue
import re
import string
import threading
from typing import Any, Callable, Dict, List, Optional

from dotenv import load_dotenv

from agents.registry import AgentRegistry
from errors import (
    ConfigurationError,
    ConflictError,
    NotFoundError,
    ValidationError,
    WorkspaceError,
)
from storage import Storage, validate_name

load_dotenv()

logger = logging.getLogger(__name__)

NODE_TYPES = ("agent", "action")
MAX_NODES = 100
MAX_EDGES = 200
MAX_TEMPLATE_LENGTH = 20000

NODE_ID_PATTERN = re.compile(r"^[A-Za-z_][A-Za-z0-9_-]{0,63}$")
FIELD_NAME_PATTERN = re.compile(r"^[A-Za-z_][A-Za-z0-9_-]*$")
STATE_PATH_PATTERN = re.compile(r"^[A-Za-z_][A-Za-z0-9_-]*(\.[A-Za-z_][A-Za-z0-9_-]*)*$")

_MISSING = object()


def _clean_template(value: Any, field_name: str) -> str:
    if value is None:
        return ""
    if not isinstance(value, str):
        raise ValidationError(f"{field_name} must be a string")
    if len(value) > MAX_TEMPLATE_LENGTH:
        raise ValidationError(f"{field_name} must be at most {MAX_TEMPLATE_LENGTH} characters")
    if "\x00" in value:
        raise ValidationError(f"{field_name} contains an invalid character")
    try:
        parsed = list(string.Formatter().parse(value))
    except ValueError as exc:
        raise ValidationError(f"{field_name} has invalid template syntax: {exc}") from exc
    for _, field, _, _ in parsed:
        if field is None:
            continue
        if not FIELD_NAME_PATTERN.match(field):
            raise ValidationError(
                f"{field_name} uses unsupported placeholder '{{{field}}}'. "
                "Use simple state names such as {collect}."
            )
    return value


def _clean_node_id(value: Any, field_name: str = "Node ID") -> str:
    if not isinstance(value, str):
        raise ValidationError(f"{field_name} must be a string")
    cleaned = value.strip()
    if not NODE_ID_PATTERN.match(cleaned):
        raise ValidationError(
            f"{field_name} must be 1-64 characters, start with a letter or underscore, "
            "and use only letters, digits, underscores, and hyphens"
        )
    return cleaned


def _clean_max_iterations(value: Any) -> int:
    if isinstance(value, bool):
        raise ValidationError("max_iterations must be an integer between 1 and 1000")
    if isinstance(value, str) and value.strip().isdigit():
        value = int(value.strip())
    if not isinstance(value, int) or not 1 <= value <= 1000:
        raise ValidationError("max_iterations must be an integer between 1 and 1000")
    return value


def _clean_description(value: Any) -> str:
    if value is None:
        return ""
    if not isinstance(value, str) or len(value) > 500:
        raise ValidationError("description must be a string of at most 500 characters")
    return value.strip()


def _clean_target(value: Any, node_ids: set, label: str) -> str:
    if isinstance(value, str) and value.strip() == "END":
        return "END"
    if not isinstance(value, str) or value.strip() not in node_ids:
        raise ValidationError(f"{label} references unknown node '{value}'")
    return value.strip()


def _clean_condition_rules(raw_rules: Any, node_ids: set) -> List[Dict[str, Any]]:
    if not isinstance(raw_rules, list) or not raw_rules or len(raw_rules) > 50:
        raise ValidationError("Conditional routes need a non-empty list of conditions")
    cleaned = []
    for raw in raw_rules:
        if not isinstance(raw, dict):
            raise ValidationError("Each condition must be an object")
        target = _clean_target(raw.get("target"), node_ids, "Conditional route")
        if raw.get("default"):
            cleaned.append({"default": True, "target": target})
            continue
        field = raw.get("field")
        if not isinstance(field, str) or not STATE_PATH_PATTERN.match(field.strip()):
            raise ValidationError("Condition field must be a state key such as 'triage' or 'review.verdict'")
        has_contains = "contains" in raw
        has_value = "value" in raw or "equals" in raw
        if has_contains and has_value:
            raise ValidationError("A condition rule can use either 'value' or 'contains', not both")
        if not has_contains and not has_value:
            raise ValidationError("A condition rule needs a 'value' or 'contains' check")
        rule: Dict[str, Any] = {"field": field.strip(), "target": target}
        if has_contains:
            expected = raw.get("contains")
            key = "contains"
        else:
            expected = raw.get("contains") if "contains" in raw else raw.get("value", raw.get("equals"))
            key = "value"
        if isinstance(expected, (dict, list)) or expected is None:
            raise ValidationError(f"Condition '{key}' must be a string, number, or boolean")
        if isinstance(expected, str) and len(expected) > 200:
            raise ValidationError(f"Condition '{key}' must be at most 200 characters")
        rule[key] = expected
        cleaned.append(rule)
    return cleaned


def _clean_conditional_edge(raw: Any, node_ids: set) -> Dict[str, Any]:
    if not isinstance(raw, dict):
        raise ValidationError("Conditional edge must be an object")
    from_node = raw.get("from")
    if not isinstance(from_node, str) or from_node not in node_ids:
        raise ValidationError(f"Conditional edge references unknown source node '{from_node}'")
    condition_name = raw.get("condition_name") or "route"
    if not isinstance(condition_name, str) or not condition_name.strip() or len(condition_name) > 100:
        raise ValidationError("condition_name must be a non-empty string of at most 100 characters")
    rules = _clean_condition_rules(raw.get("conditions"), node_ids)
    return {"from": from_node, "condition_name": condition_name.strip(), "conditions": rules}


def _check_routing(edges: List[Dict[str, str]], conditional_edges: List[Dict[str, Any]]) -> None:
    unconditional_sources = set()
    for edge in edges:
        if edge["from"] in unconditional_sources:
            raise ValidationError(
                f"Node '{edge['from']}' already has an outgoing edge. "
                "Remove it before adding another route."
            )
        unconditional_sources.add(edge["from"])
    conditional_sources = set()
    for cond_edge in conditional_edges:
        source = cond_edge["from"]
        if source in conditional_sources:
            raise ValidationError(f"Node '{source}' already has a conditional route")
        if source in unconditional_sources:
            raise ValidationError(
                f"Node '{source}' has both an edge and a conditional route. Use only one type."
            )
        conditional_sources.add(source)


class PipelineBuilder:
    def __init__(self, storage: Optional[Storage] = None, registry: Optional[AgentRegistry] = None):
        self.storage = storage or Storage()
        self.registry = registry or AgentRegistry(self.storage)

    def _clean_node(self, raw: Any, node_ids: Optional[set] = None) -> Dict[str, Any]:
        if not isinstance(raw, dict):
            raise ValidationError("Each node must be an object")
        node_id = _clean_node_id(raw.get("id"))
        if node_ids is not None and node_id in node_ids:
            raise ConflictError(f"Node '{node_id}' already exists in pipeline")
        node_type = raw.get("type", "agent")
        if node_type not in NODE_TYPES:
            raise ValidationError(f"Node '{node_id}' has unsupported type '{node_type}'. Use 'agent' or 'action'.")
        if node_type == "agent":
            agent_name = raw.get("agent_name") or node_id
            agent_name = validate_name(agent_name, "Agent")
            if not self.registry.get_agent(agent_name):
                raise ValidationError(f"Agent '{agent_name}' does not exist")
            return {
                "id": node_id,
                "type": "agent",
                "agent_name": agent_name,
                "prompt_template": _clean_template(raw.get("prompt_template", ""), "prompt_template"),
            }
        output_key = _clean_node_id(raw.get("output_key") or node_id, "output_key")
        return {
            "id": node_id,
            "type": "action",
            "output_key": output_key,
            "value_template": _clean_template(raw.get("value_template", ""), "value_template"),
        }

    def _clean_pipeline(self, config: Dict[str, Any]) -> Dict[str, Any]:
        if not isinstance(config, dict):
            raise ValidationError("Pipeline configuration must be an object")
        name = validate_name(config.get("name"), "Pipeline")
        raw_nodes = config.get("nodes", [])
        if not isinstance(raw_nodes, list) or len(raw_nodes) > MAX_NODES:
            raise ValidationError(f"nodes must be a list of at most {MAX_NODES} nodes")
        nodes = []
        node_ids: set = set()
        for raw in raw_nodes:
            node = self._clean_node(raw, node_ids)
            node_ids.add(node["id"])
            nodes.append(node)

        raw_edges = config.get("edges", [])
        if not isinstance(raw_edges, list) or len(raw_edges) > MAX_EDGES:
            raise ValidationError(f"edges must be a list of at most {MAX_EDGES} edges")
        edges = []
        for raw in raw_edges:
            if not isinstance(raw, dict):
                raise ValidationError("Each edge must be an object")
            from_node = raw.get("from")
            to_node = raw.get("to")
            if not isinstance(from_node, str) or from_node not in node_ids:
                raise ValidationError(f"Edge references unknown source node '{from_node}'")
            if not isinstance(to_node, str) or to_node not in node_ids:
                raise ValidationError(f"Edge references unknown target node '{to_node}'")
            edges.append({"from": from_node, "to": to_node})

        raw_conditional = config.get("conditional_edges", [])
        if not isinstance(raw_conditional, list) or len(raw_conditional) > MAX_NODES:
            raise ValidationError("conditional_edges must be a list")
        conditional_edges = [_clean_conditional_edge(raw, node_ids) for raw in raw_conditional]
        _check_routing(edges, conditional_edges)

        entry_point = config.get("entry_point") or ""
        if entry_point:
            if not isinstance(entry_point, str) or entry_point not in node_ids:
                raise ValidationError(f"Entry point '{entry_point}' is not a node in this pipeline")
        elif nodes:
            entry_point = nodes[0]["id"]

        return {
            "name": name,
            "description": _clean_description(config.get("description", "")),
            "nodes": nodes,
            "edges": edges,
            "conditional_edges": conditional_edges,
            "entry_point": entry_point,
            "max_iterations": _clean_max_iterations(config.get("max_iterations", 50)),
        }

    def create_pipeline(self, config: Dict[str, Any]) -> Dict[str, Any]:
        with self.storage.lock:
            pipeline = self._clean_pipeline(config)
            if self.storage.load_pipeline_by_name(pipeline["name"]):
                raise ConflictError(f"Pipeline '{pipeline['name']}' already exists")
            self.storage.save_pipeline(pipeline)
            return pipeline

    def list_pipelines(self) -> List[Dict[str, Any]]:
        return self.storage.load_pipelines()

    def get_pipeline(self, name: str) -> Optional[Dict[str, Any]]:
        return self.storage.load_pipeline_by_name(name)

    def _require_pipeline(self, name: str) -> Dict[str, Any]:
        pipeline = self.storage.load_pipeline_by_name(name)
        if not pipeline:
            raise NotFoundError(f"Pipeline '{name}' not found")
        return pipeline

    def update_pipeline(self, name: str, updates: Dict[str, Any]) -> Dict[str, Any]:
        if not isinstance(updates, dict):
            raise ValidationError("Pipeline updates must be an object")
        with self.storage.lock:
            existing = self._require_pipeline(name)
            merged = dict(existing)
            for key in (
                "name",
                "description",
                "nodes",
                "edges",
                "conditional_edges",
                "entry_point",
                "max_iterations",
            ):
                if key in updates:
                    merged[key] = updates[key]
            pipeline = self._clean_pipeline(merged)
            old_path = self.storage.pipeline_path(name)
            new_path = self.storage.pipeline_path(pipeline["name"])
            if new_path != old_path and self.storage.load_pipeline_by_name(pipeline["name"]):
                raise ConflictError(f"Pipeline '{pipeline['name']}' already exists")
            self.storage.save_pipeline(pipeline)
            if new_path != old_path:
                self.storage.delete_pipeline(name)
            return pipeline

    def delete_pipeline(self, name: str) -> None:
        with self.storage.lock:
            self.storage.delete_pipeline(name)

    def add_node(self, pipeline_name: str, node: Dict[str, Any]) -> Dict[str, Any]:
        with self.storage.lock:
            pipeline = self._require_pipeline(pipeline_name)
            nodes = list(pipeline.get("nodes", []))
            node_ids = {item["id"] for item in nodes}
            nodes.append(self._clean_node(node, node_ids))
            pipeline["nodes"] = nodes
            if not pipeline.get("entry_point"):
                pipeline["entry_point"] = nodes[0]["id"]
            self.storage.save_pipeline(pipeline)
            return pipeline

    def remove_node(self, pipeline_name: str, node_id: str) -> Dict[str, Any]:
        with self.storage.lock:
            pipeline = self._require_pipeline(pipeline_name)
            nodes = pipeline.get("nodes", [])
            if not any(node.get("id") == node_id for node in nodes):
                raise NotFoundError(f"Node '{node_id}' not found")
            pipeline["nodes"] = [node for node in nodes if node.get("id") != node_id]
            pipeline["edges"] = [
                edge
                for edge in pipeline.get("edges", [])
                if edge.get("from") != node_id and edge.get("to") != node_id
            ]
            kept_routes = []
            for cond_edge in pipeline.get("conditional_edges", []):
                if cond_edge.get("from") == node_id:
                    continue
                rules = [rule for rule in cond_edge.get("conditions", []) if rule.get("target") != node_id]
                if rules:
                    kept = dict(cond_edge)
                    kept["conditions"] = rules
                    kept_routes.append(kept)
            pipeline["conditional_edges"] = kept_routes
            if pipeline.get("entry_point") == node_id:
                remaining = pipeline["nodes"]
                pipeline["entry_point"] = remaining[0]["id"] if remaining else ""
            self.storage.save_pipeline(pipeline)
            return pipeline

    def add_edge(self, pipeline_name: str, from_node: str, to_node: str) -> Dict[str, Any]:
        with self.storage.lock:
            pipeline = self._require_pipeline(pipeline_name)
            new_edge = {"from": from_node, "to": to_node}
            pipeline["edges"] = list(pipeline.get("edges", [])) + [new_edge]
            cleaned = self._clean_pipeline(pipeline)
            self.storage.save_pipeline(cleaned)
            return cleaned

    def remove_edge(self, pipeline_name: str, from_node: str, to_node: str) -> Dict[str, Any]:
        with self.storage.lock:
            pipeline = self._require_pipeline(pipeline_name)
            edges = pipeline.get("edges", [])
            remaining = [
                edge for edge in edges if not (edge.get("from") == from_node and edge.get("to") == to_node)
            ]
            if len(remaining) == len(edges):
                raise NotFoundError(f"Edge '{from_node}' -> '{to_node}' not found")
            pipeline["edges"] = remaining
            self.storage.save_pipeline(pipeline)
            return pipeline

    def add_conditional_edge(
        self,
        pipeline_name: str,
        from_node: str,
        condition_name: str,
        conditions: List[Dict[str, Any]],
    ) -> Dict[str, Any]:
        with self.storage.lock:
            pipeline = self._require_pipeline(pipeline_name)
            new_route = {
                "from": from_node,
                "condition_name": condition_name,
                "conditions": conditions,
            }
            pipeline["conditional_edges"] = list(pipeline.get("conditional_edges", [])) + [new_route]
            cleaned = self._clean_pipeline(pipeline)
            self.storage.save_pipeline(cleaned)
            return cleaned

    def set_entry_point(self, pipeline_name: str, node_id: str) -> Dict[str, Any]:
        with self.storage.lock:
            pipeline = self._require_pipeline(pipeline_name)
            node_ids = {node["id"] for node in pipeline.get("nodes", [])}
            if node_id not in node_ids:
                raise ValidationError(f"Node '{node_id}' not found in pipeline")
            pipeline["entry_point"] = node_id
            self.storage.save_pipeline(pipeline)
            return pipeline

    @staticmethod
    def _lookup_state(state: Dict[str, Any], path: str) -> Any:
        current: Any = state
        for part in path.split("."):
            if isinstance(current, dict) and part in current:
                current = current[part]
            else:
                return _MISSING
        return current

    @staticmethod
    def _render_template(template: str, state: Dict[str, Any], label: str) -> str:
        if not template:
            return ""
        try:
            return template.format_map(state)
        except KeyError as exc:
            raise RuntimeError(f"Missing state value {exc} while rendering {label}") from exc
        except (ValueError, IndexError, AttributeError, TypeError) as exc:
            raise RuntimeError(f"Could not render {label}: {exc}") from exc

    def build_graph(self, pipeline_name: str, event_callback: Optional[Callable] = None):
        try:
            from nixagent import AgentGraph, END
        except ImportError as exc:
            raise ConfigurationError(
                "nixagent is required to execute pipelines. Install dependencies with "
                "'pip install -r requirements.txt'."
            ) from exc

        pipeline = self._require_pipeline(pipeline_name)
        pipeline = self._clean_pipeline(pipeline)
        nodes = pipeline["nodes"]
        if not nodes or not pipeline["entry_point"]:
            raise ValidationError(f"Pipeline '{pipeline_name}' has no nodes to execute")

        graph = AgentGraph()
        max_iterations = pipeline["max_iterations"]
        iterations = {"count": 0}

        def emit(event: Dict[str, Any]) -> None:
            if event_callback:
                event_callback(event)

        def tick(node_id: str) -> None:
            iterations["count"] += 1
            if iterations["count"] > max_iterations:
                raise RuntimeError(
                    f"Pipeline stopped after reaching max_iterations ({max_iterations}) at node '{node_id}'. "
                    "Check for an endless loop."
                )

        for node in nodes:
            node_id = node["id"]
            if node["type"] == "agent":
                agent_name = node["agent_name"]
                emit({
                    "type": "node_loading",
                    "node_id": node_id,
                    "node_type": "agent",
                    "agent_name": agent_name,
                    "message": f"Loading agent '{agent_name}' for node '{node_id}'...",
                })
                agent = self.registry.instantiate_agent(agent_name)
                prompt_template = node["prompt_template"]

                def make_agent_fn(a: Any, nid: str, a_name: str, tmpl: str):
                    def fn(state: Dict[str, Any]) -> Dict[str, Any]:
                        tick(nid)
                        emit({
                            "type": "node_start",
                            "node_id": nid,
                            "node_type": "agent",
                            "agent_name": a_name,
                            "message": f"Running agent '{a_name}' (node: {nid})...",
                            "state_keys": list(state.keys()),
                        })
                        try:
                            prompt = self._render_template(tmpl, state, f"node '{nid}' prompt")
                            emit({
                                "type": "node_input",
                                "node_id": nid,
                                "message": f"Input: {prompt[:200]}" + ("..." if len(prompt) > 200 else ""),
                            })
                            result = a.run(user_prompt=prompt)
                            if not isinstance(result, str):
                                result = str(result)
                            preview = result[:300] + "..." if len(result) > 300 else result
                            emit({
                                "type": "node_complete",
                                "node_id": nid,
                                "agent_name": a_name,
                                "message": f"Agent '{a_name}' completed.",
                                "result_preview": preview,
                            })
                            return {nid: result}
                        except Exception as exc:
                            emit({"type": "node_error", "node_id": nid, "message": str(exc)})
                            raise

                    return fn

                graph.add_node(node_id, make_agent_fn(agent, node_id, agent_name, prompt_template))
            else:
                output_key = node["output_key"]
                value_template = node["value_template"]

                def make_action_fn(nid: str, key: str, tmpl: str):
                    def fn(state: Dict[str, Any]) -> Dict[str, Any]:
                        tick(nid)
                        emit({
                            "type": "node_start",
                            "node_id": nid,
                            "node_type": "action",
                            "message": f"Running action at '{nid}'...",
                        })
                        try:
                            value = self._render_template(tmpl, state, f"action '{nid}'")
                            preview = value[:300] + "..." if len(value) > 300 else value
                            emit({
                                "type": "node_complete",
                                "node_id": nid,
                                "message": f"Action '{nid}' completed.",
                                "result_preview": preview,
                            })
                            return {key: value}
                        except Exception as exc:
                            emit({"type": "node_error", "node_id": nid, "message": str(exc)})
                            raise

                    return fn

                graph.add_node(node_id, make_action_fn(node_id, output_key, value_template))

        for edge in pipeline["edges"]:
            graph.add_edge(edge["from"], edge["to"])
            emit({"type": "edge_added", "from": edge["from"], "to": edge["to"]})

        for cond_edge in pipeline["conditional_edges"]:
            rules = cond_edge["conditions"]
            source = cond_edge["from"]

            def make_router(route_rules: List[Dict[str, Any]]):
                def router(state: Dict[str, Any]) -> str:
                    target = "END"
                    for rule in route_rules:
                        if rule.get("default"):
                            target = rule["target"]
                            break
                        actual = self._lookup_state(state, rule["field"])
                        if "contains" in rule:
                            matched = actual is not _MISSING and actual is not None and str(rule["contains"]) in str(actual)
                        else:
                            expected = rule.get("value")
                            matched = actual is not _MISSING and (
                                actual == expected or str(actual) == str(expected)
                            )
                        if matched:
                            target = rule["target"]
                            break
                    return END if target == "END" else target

                return router

            graph.add_conditional_edges(source, make_router(rules))

        graph.set_entry_point(pipeline["entry_point"])
        return graph

    @staticmethod
    def _clean_initial_state(initial_state: Any) -> Dict[str, Any]:
        if initial_state is None:
            return {}
        if not isinstance(initial_state, dict):
            raise ValidationError("initial_state must be a JSON object")
        return dict(initial_state)

    def execute_pipeline(self, pipeline_name: str, initial_state: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        state = self._clean_initial_state(initial_state)
        graph = self.build_graph(pipeline_name)
        try:
            return graph.run(state)
        except WorkspaceError:
            raise
        except Exception as exc:
            logger.exception("Pipeline execution failed for '%s'", pipeline_name)
            raise WorkspaceError(str(exc) or "Pipeline execution failed.", 500) from exc

    def execute_pipeline_streaming(self, pipeline_name: str, initial_state: Optional[Dict[str, Any]] = None):
        state = self._clean_initial_state(initial_state)
        pipeline = self._require_pipeline(pipeline_name)

        events: "queue.Queue[Optional[Dict[str, Any]]]" = queue.Queue()

        def run_pipeline() -> None:
            try:
                events.put({
                    "type": "pipeline_start",
                    "pipeline": pipeline["name"],
                    "node_count": len(pipeline.get("nodes", [])),
                    "entry_point": pipeline.get("entry_point", ""),
                })
                graph = self.build_graph(pipeline_name, event_callback=events.put)
                result = graph.run(state)
                events.put({"type": "pipeline_complete", "result": result})
            except WorkspaceError as exc:
                events.put({"type": "pipeline_error", "message": exc.message})
            except Exception as exc:
                logger.exception("Pipeline execution failed for '%s'", pipeline_name)
                events.put({"type": "pipeline_error", "message": str(exc)})
            finally:
                events.put(None)

        thread = threading.Thread(target=run_pipeline, daemon=True)
        thread.start()
        while True:
            item = events.get()
            if item is None:
                break
            yield f"data: {json.dumps(item)}\n\n"

    def get_pipeline_card_data(self) -> List[List[str]]:
        rows = []
        for pipeline in self.list_pipelines():
            rows.append([
                pipeline["name"],
                pipeline.get("description", ""),
                str(len(pipeline.get("nodes", []))),
                pipeline.get("entry_point", ""),
            ])
        return rows
