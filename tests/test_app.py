import atexit
import json
import logging
import os
import shutil
import sys
import tempfile
import unittest
import uuid

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

_IMPORT_DATA = tempfile.mkdtemp(prefix="agent-workspace-import-")
os.environ["AGENT_WORKSPACE_DATA_DIR"] = _IMPORT_DATA
atexit.register(shutil.rmtree, _IMPORT_DATA, True)

from app import APP_NAME, create_app  # noqa: E402

logging.disable(logging.CRITICAL)

SEED_DIR = os.path.join(PROJECT_ROOT, "storage")
FAKE_ADMIN_TOKEN = "test-admin-token-placeholder"


class WorkspaceTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="agent-workspace-test-")
        self.addCleanup(self.tmp.cleanup)
        self._app_counter = 0
        self.client = self.make_app().test_client()

    def make_app(self, **overrides):
        self._app_counter += 1
        suffix = f"{self._app_counter}-{uuid.uuid4().hex[:8]}"
        config = {
            "DATA_DIR": os.path.join(self.tmp.name, f"data-{suffix}"),
            "SEED_DIR": SEED_DIR,
            "ENV_FILE": os.path.join(self.tmp.name, f"env-{suffix}"),
            "DEMO_MODE": True,
            "ADMIN_TOKEN": "",
            "IS_VERCEL": False,
            "ALLOW_DEMO_WRITES": True,
        }
        config.update(overrides)
        application = create_app(config)
        application.config["TESTING"] = True
        return application

    @staticmethod
    def stream_events(response):
        events = []
        body = response.get_data(as_text=True)
        for line in body.splitlines():
            if line.startswith("data: "):
                events.append(json.loads(line[6:]))
        return events

    def create_agent(self, client, name, **extra):
        payload = {
            "name": name,
            "system_prompt": "You are a careful reviewer.",
            "provider": "openai",
            "use_builtin_tools": True,
            "disabled_tools": [],
            "capabilities": "Review",
            "checkpoint_dir": "",
        }
        payload.update(extra)
        return client.post("/api/agents", json=payload)

    # Pages and brand

    def test_pages_branding_and_security_headers(self):
        res = self.client.get("/")
        self.assertEqual(res.status_code, 200)
        html = res.get_data(as_text=True)
        self.assertIn(APP_NAME, html)
        self.assertNotIn("onclick=", html)
        self.assertNotIn("onsubmit=", html)
        self.assertNotIn("<script>", html)
        self.assertIn("script-src 'self'", res.headers["Content-Security-Policy"])
        self.assertEqual(res.headers["X-Content-Type-Options"], "nosniff")
        self.assertEqual(res.headers["X-Frame-Options"], "DENY")

        res = self.client.get("/execute/Research%20Brief")
        self.assertEqual(res.status_code, 200)
        html = res.get_data(as_text=True)
        self.assertIn("Research Brief", html)
        self.assertIn("pipeline-data", html)
        self.assertNotIn("<script>", html)

        self.assertEqual(self.client.get("/execute/No%20Such%20Pipeline").status_code, 404)
        missing_api = self.client.get("/api/pipelines/No%20Such%20Pipeline")
        self.assertEqual(missing_api.status_code, 404)
        self.assertIn("error", missing_api.get_json())

    def test_seed_data_and_demo_status(self):
        status = self.client.get("/api/status").get_json()
        self.assertEqual(status["app_name"], APP_NAME)
        self.assertTrue(status["demo_mode"])
        self.assertFalse(status["read_only"])
        self.assertTrue(status["can_edit"])
        self.assertTrue(status["can_execute"])
        self.assertTrue(status["can_persist_settings"])
        self.assertFalse(status["admin_required"])

        agents = self.client.get("/api/agents").get_json()
        self.assertEqual(len(agents), 7)
        names = {agent["name"] for agent in agents}
        self.assertTrue({"browser-agent", "developer", "tester", "reporter"} <= names)
        pipelines = self.client.get("/api/pipelines").get_json()
        self.assertEqual({p["name"] for p in pipelines}, {"Research Brief", "Release Readiness"})
        for pipeline in pipelines:
            node_ids = {node["id"] for node in pipeline["nodes"]}
            for edge in pipeline["edges"]:
                self.assertIn(edge["from"], node_ids)
                self.assertIn(edge["to"], node_ids)

    # Agents

    def test_agent_crud_and_validation(self):
        res = self.create_agent(self.client, "Alex Reviewer")
        self.assertEqual(res.status_code, 201)
        record = res.get_json()
        self.assertEqual(record["name"], "Alex Reviewer")
        self.assertEqual(record["provider"], "openai")
        self.assertNotIn("custom_tools", record)

        self.assertEqual(self.create_agent(self.client, "Alex Reviewer").status_code, 409)
        self.assertEqual(self.client.post("/api/agents", json={}).status_code, 400)
        self.assertEqual(self.create_agent(self.client, "../escape").status_code, 400)
        self.assertEqual(self.create_agent(self.client, "Bad Provider", provider="unknown").status_code, 400)
        self.assertEqual(self.create_agent(self.client, "Bad Tools", disabled_tools="rm").status_code, 400)
        self.assertEqual(self.create_agent(self.client, "Bad Dir", checkpoint_dir="../outside").status_code, 400)
        self.assertEqual(self.create_agent(self.client, "Bad Flags", use_builtin_tools="yes").status_code, 400)

        res = self.client.put("/api/agents/Alex%20Reviewer", json={"name": "Jordan Reviewer", "capabilities": "QA"})
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.get_json()["name"], "Jordan Reviewer")
        self.assertEqual(self.client.get("/api/agents/Alex%20Reviewer").status_code, 404)
        self.assertEqual(self.client.get("/api/agents/Jordan%20Reviewer").get_json()["capabilities"], "QA")
        self.assertEqual(self.client.put("/api/agents/Jordan%20Reviewer", json={"name": "reporter"}).status_code, 409)
        self.assertEqual(self.client.put("/api/agents/Missing", json={"capabilities": "x"}).status_code, 404)

        res = self.client.post("/api/agents/Jordan%20Reviewer/instantiate")
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.get_json()["mode"], "demo")

        self.assertEqual(self.client.delete("/api/agents/Jordan%20Reviewer").status_code, 200)
        self.assertEqual(self.client.delete("/api/agents/Jordan%20Reviewer").status_code, 404)
        self.assertEqual(self.client.post("/api/agents/Missing/instantiate").status_code, 404)

    # Pipelines

    def test_pipeline_crud_validation_and_traversal_guards(self):
        pipeline = {
            "name": "Sample Flow",
            "description": "Collect a topic and summarize it.",
            "nodes": [
                {"id": "collect", "type": "action", "value_template": "topic: {topic}"},
                {"id": "write", "type": "agent", "agent_name": "reporter", "prompt_template": "Summarize: {collect}"},
            ],
            "edges": [{"from": "collect", "to": "write"}],
            "max_iterations": 10,
        }
        res = self.client.post("/api/pipelines", json=pipeline)
        self.assertEqual(res.status_code, 201)
        created = res.get_json()
        self.assertEqual(created["entry_point"], "collect")
        self.assertEqual(created["nodes"][0]["output_key"], "collect")

        res = self.client.post("/api/pipelines/Sample%20Flow/execute", json={"initial_state": {"topic": "demo"}})
        self.assertEqual(res.status_code, 200)
        result = res.get_json()["result"]
        self.assertEqual(result["collect"], "topic: demo")
        self.assertIn("topic: demo", result["write"])

        self.assertEqual(self.client.post("/api/pipelines", json=pipeline).status_code, 409)
        self.assertEqual(self.client.post("/api/pipelines", json={"name": "../evil", "nodes": []}).status_code, 400)
        self.assertEqual(self.client.post("/api/pipelines", json={"name": "Dup Slug", "nodes": []}).status_code, 201)
        self.assertEqual(self.client.post("/api/pipelines", json={"name": "Dup_Slug", "nodes": []}).status_code, 409)

        bad_type = {"name": "Bad Type", "nodes": [{"id": "x", "type": "condition"}]}
        self.assertEqual(self.client.post("/api/pipelines", json=bad_type).status_code, 400)
        missing_agent = {"name": "Missing Agent", "nodes": [{"id": "x", "type": "agent", "agent_name": "nobody"}]}
        self.assertEqual(self.client.post("/api/pipelines", json=missing_agent).status_code, 400)
        bad_edge = {
            "name": "Bad Edge",
            "nodes": [{"id": "a", "type": "action"}],
            "edges": [{"from": "a", "to": "ghost"}],
        }
        self.assertEqual(self.client.post("/api/pipelines", json=bad_edge).status_code, 400)
        bad_template = {"name": "Bad Template", "nodes": [{"id": "a", "type": "action", "value_template": "{x.__class__}"}]}
        self.assertEqual(self.client.post("/api/pipelines", json=bad_template).status_code, 400)
        bad_node_id = {"name": "Bad Node", "nodes": [{"id": "../x", "type": "action"}]}
        self.assertEqual(self.client.post("/api/pipelines", json=bad_node_id).status_code, 400)
        two_out = {
            "name": "Two Out",
            "nodes": [{"id": "a", "type": "action"}, {"id": "b", "type": "action"}, {"id": "c", "type": "action"}],
            "edges": [{"from": "a", "to": "b"}, {"from": "a", "to": "c"}],
        }
        self.assertEqual(self.client.post("/api/pipelines", json=two_out).status_code, 400)

        # Node and edge endpoints
        res = self.client.post("/api/pipelines/Sample%20Flow/nodes", json={"id": "extra", "type": "action", "value_template": "done"})
        self.assertEqual(res.status_code, 200)
        self.assertEqual(len(res.get_json()["nodes"]), 3)
        self.assertEqual(self.client.post("/api/pipelines/Sample%20Flow/nodes", json={"id": "extra", "type": "action"}).status_code, 409)
        # collect already has an outgoing edge
        self.assertEqual(
            self.client.post("/api/pipelines/Sample%20Flow/edges", json={"from": "collect", "to": "extra"}).status_code, 400
        )
        self.assertEqual(
            self.client.delete("/api/pipelines/Sample%20Flow/edges", json={"from": "collect", "to": "write"}).status_code, 200
        )
        self.assertEqual(
            self.client.post("/api/pipelines/Sample%20Flow/edges", json={"from": "collect", "to": "extra"}).status_code, 200
        )
        self.assertEqual(
            self.client.post("/api/pipelines/Sample%20Flow/entry-point", json={"node_id": "write"}).status_code, 200
        )
        self.assertEqual(
            self.client.post("/api/pipelines/Sample%20Flow/entry-point", json={"node_id": "ghost"}).status_code, 400
        )
        self.assertEqual(self.client.delete("/api/pipelines/Sample%20Flow/nodes/ghost").status_code, 404)
        res = self.client.delete("/api/pipelines/Sample%20Flow/nodes/extra")
        self.assertEqual(res.status_code, 200)
        data = res.get_json()
        self.assertEqual(data["entry_point"], "write")
        self.assertEqual(data["edges"], [])

        # Update and rename
        res = self.client.put("/api/pipelines/Sample%20Flow", json={"name": "Sample Flow Renamed", "description": "Updated"})
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.get_json()["name"], "Sample Flow Renamed")
        self.assertEqual(self.client.get("/api/pipelines/Sample%20Flow").status_code, 404)
        self.assertEqual(self.client.get("/api/pipelines/Sample%20Flow%20Renamed").get_json()["description"], "Updated")

        # Invalid updates must not destroy or partially overwrite the pipeline
        bad_update = {"nodes": [{"id": "collect", "type": "action"}, {"id": "write", "type": "agent", "agent_name": "reporter"}], "edges": []}
        self.assertEqual(self.client.put("/api/pipelines/Sample%20Flow%20Renamed", json=bad_update).status_code, 200)
        self.assertEqual(self.client.put("/api/pipelines/Sample%20Flow%20Renamed", json={"nodes": []}).status_code, 400)
        self.assertEqual(self.client.put("/api/pipelines/Sample%20Flow%20Renamed", json={"entry_point": "ghost"}).status_code, 400)
        self.assertEqual(self.client.get("/api/pipelines/Sample%20Flow%20Renamed").status_code, 200)
        self.assertEqual(len(self.client.get("/api/pipelines/Sample%20Flow%20Renamed").get_json()["nodes"]), 2)

        self.assertEqual(self.client.delete("/api/pipelines/Sample%20Flow%20Renamed").status_code, 200)
        self.assertEqual(self.client.delete("/api/pipelines/Sample%20Flow%20Renamed").status_code, 404)

    # Execution

    def test_seed_pipelines_execute_and_stream(self):
        res = self.client.post("/api/pipelines/Research%20Brief/execute", json={"initial_state": {}})
        self.assertEqual(res.status_code, 200)
        result = res.get_json()["result"]
        self.assertIn("brief_header", result)
        self.assertIn("Demo report", result["write"])
        self.assertIn("Agent Workspace demo brief", result["write"])

        res = self.client.post("/api/pipelines/Release%20Readiness/stream", json={"initial_state": {}})
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.mimetype, "text/event-stream")
        events = self.stream_events(res)
        types = [event["type"] for event in events]
        self.assertEqual(types.count("pipeline_start"), 1)
        self.assertEqual(types.count("pipeline_complete"), 1)
        self.assertEqual(types.count("node_complete"), 3)
        self.assertNotIn("pipeline_error", types)
        final = next(event for event in events if event["type"] == "pipeline_complete")
        self.assertTrue({"plan", "verify", "report"} <= set(final["result"].keys()))

        self.assertEqual(self.client.post("/api/pipelines/Release%20Readiness/execute", json={"initial_state": []}).status_code, 400)
        self.assertEqual(self.client.post("/api/pipelines/Ghost/execute", json={}).status_code, 404)
        self.assertEqual(self.client.post("/api/pipelines/Ghost/stream", json={}).status_code, 404)

    def test_conditional_routing_loop_limit_and_max_iterations(self):
        pipeline = {
            "name": "Triage Demo",
            "nodes": [
                {"id": "classify", "type": "action", "value_template": "{level}"},
                {"id": "escalate", "type": "agent", "agent_name": "reporter", "prompt_template": "Escalated: {classify}"},
                {"id": "standard", "type": "agent", "agent_name": "reporter", "prompt_template": "Standard: {classify}"},
            ],
            "conditional_edges": [
                {
                    "from": "classify",
                    "condition_name": "level",
                    "conditions": [
                        {"field": "classify", "value": "urgent", "target": "escalate"},
                        {"default": True, "target": "standard"},
                    ],
                }
            ],
            "entry_point": "classify",
            "max_iterations": 10,
        }
        res = self.client.post("/api/pipelines", json=pipeline)
        self.assertEqual(res.status_code, 201)

        urgent = self.client.post("/api/pipelines/Triage%20Demo/execute", json={"initial_state": {"level": "urgent"}}).get_json()["result"]
        self.assertIn("escalate", urgent)
        self.assertNotIn("standard", urgent)
        self.assertIn("Escalated: urgent", urgent["escalate"])

        normal = self.client.post("/api/pipelines/Triage%20Demo/execute", json={"initial_state": {"level": "low"}}).get_json()["result"]
        self.assertIn("standard", normal)
        self.assertNotIn("escalate", normal)

        conflict = dict(pipeline)
        conflict["name"] = "Route Conflict"
        conflict["edges"] = [{"from": "classify", "to": "standard"}]
        self.assertEqual(self.client.post("/api/pipelines", json=conflict).status_code, 400)

        loop = {
            "name": "Loop Demo",
            "nodes": [{"id": "tick", "type": "action", "value_template": "tick"}],
            "edges": [{"from": "tick", "to": "tick"}],
            "max_iterations": 3,
        }
        self.assertEqual(self.client.post("/api/pipelines", json=loop).status_code, 201)
        res = self.client.post("/api/pipelines/Loop%20Demo/stream", json={"initial_state": {}})
        events = self.stream_events(res)
        types = [event["type"] for event in events]
        self.assertIn("pipeline_error", types)
        self.assertNotIn("pipeline_complete", types)
        error = next(event for event in events if event["type"] == "pipeline_error")
        self.assertIn("max_iterations", error["message"])

        res = self.client.post("/api/pipelines/Loop%20Demo/execute", json={})
        self.assertEqual(res.status_code, 500)
        body = res.get_json()
        self.assertIn("max_iterations", body["error"])
        self.assertNotIn("traceback", body)

        empty = {"name": "Empty Demo", "nodes": []}
        self.assertEqual(self.client.post("/api/pipelines", json=empty).status_code, 201)
        self.assertEqual(self.client.post("/api/pipelines/Empty%20Demo/stream", json={}).status_code, 400)

    def test_action_nodes_are_safe_templates_not_python(self):
        payload = {
            "name": "Template Only",
            "nodes": [
                {"id": "note", "type": "action", "value_template": "__import__('os').system('echo should_not_run')"},
            ],
        }
        res = self.client.post("/api/pipelines", json=payload)
        self.assertEqual(res.status_code, 201)
        res = self.client.post("/api/pipelines/Template%20Only/execute", json={})
        self.assertEqual(res.status_code, 200)
        result = res.get_json()["result"]
        self.assertEqual(result["note"], "__import__('os').system('echo should_not_run')")

    def test_execute_page_escapes_pipeline_payload(self):
        payload = {
            "name": "XSS Probe",
            "nodes": [
                {
                    "id": "step",
                    "type": "agent",
                    "agent_name": "reporter",
                    "prompt_template": "</script><script>alert(1)</script>",
                }
            ],
        }
        res = self.client.post("/api/pipelines", json=payload)
        self.assertEqual(res.status_code, 201)
        html = self.client.get("/execute/XSS%20Probe").get_data(as_text=True)
        self.assertNotIn("<script>alert(1)</script>", html)
        self.assertIn("\\u003c/script\\u003e", html)

    def test_live_mode_preflights_provider_keys(self):
        key_names = ("OPENAI_API_KEY", "ANTHROPIC_API_KEY", "GEMINI_API_KEY", "VERTEX_API_KEY")
        saved = {name: os.environ.pop(name, None) for name in key_names}
        try:
            client = self.make_app(DEMO_MODE=False, ENV_FILE=os.path.join(self.tmp.name, "live.env")).test_client()
            self.assertEqual(client.get("/api/status").get_json()["mode"], "live")
            res = client.post("/api/pipelines/Research%20Brief/execute", json={})
            self.assertEqual(res.status_code, 503)
            self.assertIn("No API key is configured", res.get_json()["error"])
            events = self.stream_events(client.post("/api/pipelines/Research%20Brief/stream", json={}))
            error = next(event for event in events if event["type"] == "pipeline_error")
            self.assertIn("No API key is configured", error["message"])

            os.environ["OPENAI_API_KEY"] = "test-placeholder-not-a-real-key"
            live_client = self.make_app(DEMO_MODE=False, ENV_FILE=os.path.join(self.tmp.name, "live.env")).test_client()
            res = live_client.post("/api/agents/reporter/instantiate")
            self.assertEqual(res.status_code, 200)
            self.assertEqual(res.get_json()["mode"], "live")
        finally:
            for name, value in saved.items():
                if value is None:
                    os.environ.pop(name, None)
                else:
                    os.environ[name] = value

    # Settings

    def test_settings_write_is_quoted_and_never_echoes_secrets(self):
        env_file = os.path.join(self.tmp.name, "settings.env")
        client = self.make_app(ENV_FILE=env_file, DEMO_MODE=False).test_client()
        with open(env_file, "w", encoding="utf-8") as handle:
            handle.write("# keep this comment\nOPENAI_API_KEY=\"old-value\"\nCUSTOM_SETTING=keep-me\n")

        fake_key = "test-placeholder-not-a-real-key"
        res = client.post(
            "/api/settings",
            json={
                "provider": "anthropic",
                "openai_api_key": fake_key,
                "openai_model": "gpt-4o-mini",
                "openai_base_url": "https://api.openai.com/v1",
                "anthropic_api_key": "",
                "max_iterations": "30",
                "log_level": "warning",
            },
        )
        self.assertEqual(res.status_code, 200)
        self.assertNotIn(fake_key, res.get_data(as_text=True))
        with open(env_file, encoding="utf-8") as handle:
            content = handle.read()
        self.assertIn("# keep this comment", content)
        self.assertIn("CUSTOM_SETTING=keep-me", content)
        self.assertIn('PROVIDER="anthropic"', content)
        self.assertIn('MAX_ITERATIONS="30"', content)
        self.assertIn('LOG_LEVEL="WARNING"', content)
        self.assertEqual(content.count("OPENAI_API_KEY="), 1)
        self.assertNotIn("old-value", content)
        self.assertIn(f'OPENAI_API_KEY="{fake_key}"', content)

        for bad in (
            {"provider": "other"},
            {"openai_base_url": "ftp://example.com"},
            {"openai_base_url": "https://user:placeholder@example.com/v1"},
            {"max_iterations": "0"},
            {"max_iterations": "abc"},
            {"log_level": "LOUD"},
            {"openai_api_key": "line1\nINJECTED=1"},
            {"openai_model": "bad model name!"},
        ):
            self.assertEqual(client.post("/api/settings", json=bad).status_code, 400, bad)

        old_key = os.environ.get("OPENAI_API_KEY")
        os.environ["OPENAI_API_KEY"] = fake_key
        try:
            res = client.get("/api/settings")
            self.assertEqual(res.status_code, 200)
            self.assertTrue(res.get_json()["openai_api_key_set"])
            self.assertNotIn(fake_key, res.get_data(as_text=True))
        finally:
            if old_key is None:
                os.environ.pop("OPENAI_API_KEY", None)
            else:
                os.environ["OPENAI_API_KEY"] = old_key

    # Auth and deployment modes

    def test_admin_token_protects_edits_and_runs(self):
        env_file = os.path.join(self.tmp.name, "admin.env")
        client = self.make_app(ADMIN_TOKEN=FAKE_ADMIN_TOKEN, ENV_FILE=env_file).test_client()
        headers = {"X-Admin-Token": FAKE_ADMIN_TOKEN}

        status = client.get("/api/status").get_json()
        self.assertTrue(status["admin_required"])
        self.assertFalse(status["admin_authorized"])
        self.assertTrue(status["read_only"])
        self.assertFalse(status["can_edit"])
        self.assertFalse(status["can_execute"])

        self.assertEqual(client.get("/api/agents").status_code, 200)
        self.assertEqual(self.create_agent(client, "Locked Agent").status_code, 401)
        res = client.post("/api/agents", json={"name": "Locked Agent 2"}, headers={"X-Admin-Token": "wrong"})
        self.assertEqual(res.status_code, 401)
        res = client.post("/api/agents", json={"name": "Unlocked Agent"}, headers=headers)
        self.assertEqual(res.status_code, 201)
        res = client.post("/api/agents", json={"name": "Bearer Agent"}, headers={"Authorization": f"Bearer {FAKE_ADMIN_TOKEN}"})
        self.assertEqual(res.status_code, 201)
        self.assertEqual(client.post("/api/pipelines/Research%20Brief/execute", json={}).status_code, 401)
        self.assertEqual(client.post("/api/pipelines/Research%20Brief/stream", json={}).status_code, 401)
        self.assertEqual(client.post("/api/pipelines/Research%20Brief/execute", json={}, headers=headers).status_code, 200)
        self.assertEqual(client.post("/api/settings", json={"log_level": "DEBUG"}).status_code, 401)
        self.assertEqual(client.post("/api/settings", json={"log_level": "DEBUG"}, headers=headers).status_code, 200)

        status = client.get("/api/status", headers=headers).get_json()
        self.assertTrue(status["admin_authorized"])
        self.assertFalse(status["read_only"])
        self.assertTrue(status["can_execute"])

    def test_vercel_demo_is_read_only_but_can_run(self):
        client = self.make_app(IS_VERCEL=True, ALLOW_DEMO_WRITES=False).test_client()
        status = client.get("/api/status").get_json()
        self.assertTrue(status["demo_mode"])
        self.assertTrue(status["read_only"])
        self.assertFalse(status["can_edit"])
        self.assertTrue(status["can_execute"])
        self.assertFalse(status["can_persist_settings"])

        self.assertEqual(self.create_agent(client, "Blocked Agent").status_code, 403)
        self.assertEqual(client.post("/api/pipelines/Research%20Brief/execute", json={}).status_code, 200)
        self.assertEqual(client.post("/api/pipelines/Research%20Brief/stream", json={}).status_code, 200)
        self.assertEqual(client.post("/api/settings", json={"log_level": "DEBUG"}).status_code, 403)

        writable = self.make_app(IS_VERCEL=True, ALLOW_DEMO_WRITES=True).test_client()
        self.assertTrue(writable.get("/api/status").get_json()["can_edit"])
        self.assertEqual(self.create_agent(writable, "Temporary Agent").status_code, 201)
        res = writable.post("/api/settings", json={"log_level": "DEBUG"})
        self.assertEqual(res.status_code, 403)
        self.assertIn("Vercel", res.get_json()["error"])

        live_locked = self.make_app(IS_VERCEL=True, DEMO_MODE=False, ALLOW_DEMO_WRITES=False).test_client()
        self.assertFalse(live_locked.get("/api/status").get_json()["can_execute"])
        self.assertEqual(live_locked.post("/api/pipelines/Research%20Brief/execute", json={}).status_code, 403)

    def test_vercel_runtime_seeds_writable_data_dir(self):
        client = self.make_app(IS_VERCEL=True).test_client()
        self.assertEqual(len(client.get("/api/agents").get_json()), 7)
        self.assertEqual(len(client.get("/api/pipelines").get_json()), 2)


if __name__ == "__main__":
    unittest.main()
