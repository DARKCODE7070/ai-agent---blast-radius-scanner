"""Tests for the web app's integration layer (UI/UX role).

Run from the project root:   python -m unittest tests.test_webapp -v

Shared files are redirected to a temporary folder, and the workflow runner is
replaced with a fake, so no test touches the real servers.json / form.json /
output_from_llm.json, opens a network connection, or calls the LLM.
"""

from __future__ import annotations

import asyncio
import copy
import json
import shutil
import tempfile
import unittest
from pathlib import Path

import httpx
from fastapi.testclient import TestClient

import attack_path
import graph_builder
import main
import workflow
from schemas import BlastRadius, Output, Resource
from services import auto_fixer_adapter, files, graph_adapter, mcp_service, runner, what_if_adapter
from services.runner import CommandResult

ROOT = Path(__file__).resolve().parent.parent
VALID_SERVERS = {"mcpServers": {"calendly": {"transport": "http", "url": "https://mcp.calendly.com/"}}}


class AppTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        for name in ("output_from_llm.json", "sample.json", "tool_catalog.json", "form.json"):
            shutil.copy(ROOT / name, self.tmp / name)
        self._paths, self._runner, self._lock = files.paths, runner.runner, files.workflow_lock
        files.paths = files.ProjectPaths(root=self.tmp, code_dir=self.tmp)
        mcp_service.last_discovery.update(ok=None, at=None, error=None)
        auto_fixer_adapter.set_provider(None)
        self.client = TestClient(main.app)

    def tearDown(self):
        files.paths, runner.runner, files.workflow_lock = self._paths, self._runner, self._lock
        auto_fixer_adapter.set_provider(None)
        shutil.rmtree(self.tmp, ignore_errors=True)

    def fake_runner(self, result: CommandResult, effect=None):
        calls = []

        async def fake(args, cwd, timeout):
            calls.append(args)
            if effect:
                effect(args)
            return result

        runner.runner = fake
        return calls


# 1 ------------------------------------------------------------------ servers.json
class TestServerConfig(AppTestCase):
    def test_invalid_config_never_overwrites_servers_json(self):
        (self.tmp / "servers.json").write_text(json.dumps(VALID_SERVERS), encoding="utf-8")
        before = (self.tmp / "servers.json").read_bytes()
        for bad in (
            {"mcpServers": {"bad name!": {"transport": "http", "url": "https://x.example"}}},
            {"mcpServers": {"x": {"transport": "ftp", "url": "https://x.example"}}},
            {"mcpServers": {"x": {"transport": "http", "url": "not a url"}}},
            {"mcpServers": {}},
            {"mcpServers": {"x": {"transport": "http", "url": "https://x.example", "extra": 1}}},
            ["not", "an", "object"],
        ):
            response = self.client.post("/api/mcp/config", json=bad)
            self.assertEqual(response.status_code, 422, bad)
            self.assertEqual((self.tmp / "servers.json").read_bytes(), before)
        self.assertEqual(list(self.tmp.glob(".servers.json.*.tmp")), [])

    def test_valid_config_is_saved_atomically(self):
        payload = {"mcpServers": {"calendly": {"transport": "http", "url": "https://mcp.calendly.com"},
                                  "github": {"transport": "streamable_http", "url": "https://api.example.com/mcp/"}}}
        response = self.client.post("/api/mcp/config", json=payload)
        self.assertEqual(response.status_code, 200, response.text)
        saved = json.loads((self.tmp / "servers.json").read_text(encoding="utf-8"))
        self.assertEqual(set(saved["mcpServers"]), {"calendly", "github"})
        self.assertEqual(saved["mcpServers"]["github"]["transport"], "streamable_http")
        self.assertEqual(list(self.tmp.glob("*.tmp")), [])

    def test_secrets_are_masked_and_kept(self):
        secret_cfg = {"mcpServers": {"gh": {"transport": "http", "url": "https://gh.example/mcp",
                                            "auth": {"type": "oauth", "client_id": "abc", "client_secret": "s3cr3t-value"}}}}
        (self.tmp / "servers.json").write_text(json.dumps(secret_cfg), encoding="utf-8")
        shown = self.client.get("/api/mcp/config").json()
        self.assertNotIn("s3cr3t-value", json.dumps(shown))
        self.assertEqual(shown["config"]["mcpServers"]["gh"]["auth"]["client_secret"], files.REDACTED)
        # Saving the masked config back keeps the stored secret.
        self.assertEqual(self.client.post("/api/mcp/config", json=shown["config"]).status_code, 200)
        saved = json.loads((self.tmp / "servers.json").read_text(encoding="utf-8"))
        self.assertEqual(saved["mcpServers"]["gh"]["auth"]["client_secret"], "s3cr3t-value")

    def test_error_text_is_redacted(self):
        text = files.redact_text("Failed: Bearer abcdefghijklmnop at https://x.example/cb?code=123&state=9 key=AIzaSyA1234567890123456789012")
        self.assertNotIn("abcdefghijklmnop", text)
        self.assertNotIn("code=123", text)
        self.assertNotIn("AIzaSyA", text)


# 3 ------------------------------------------------------------------ discovery
class TestDiscovery(AppTestCase):
    def test_discovery_failure_blocks_progress(self):
        (self.tmp / "servers.json").write_text(json.dumps(VALID_SERVERS), encoding="utf-8")
        catalog_before = (self.tmp / "tool_catalog.json").read_bytes()
        calls = self.fake_runner(CommandResult(False, 1, "RuntimeError: Failed to scan calendly: ConnectError"))
        response = self.client.post("/api/mcp/discover")
        self.assertEqual(response.status_code, 502)
        self.assertFalse(response.json()["detail"]["ok"])
        self.assertIn("Failed to scan", response.json()["detail"]["error"])
        self.assertEqual(calls, [["discover", "servers.json"]])        # the team's own CLI
        self.assertFalse(self.client.get("/api/status").json()["discovery"]["ok"])
        self.assertEqual((self.tmp / "tool_catalog.json").read_bytes(), catalog_before)

    def test_discovery_needs_a_saved_config(self):
        self.fake_runner(CommandResult(True, 0))
        self.assertEqual(self.client.post("/api/mcp/discover").status_code, 409)

    def test_discovery_success_returns_catalog(self):
        (self.tmp / "servers.json").write_text(json.dumps(VALID_SERVERS), encoding="utf-8")
        self.fake_runner(CommandResult(True, 0, seconds=1.2))
        body = self.client.post("/api/mcp/discover").json()
        self.assertTrue(body["ok"])
        self.assertEqual(body["servers"][0]["server_id"], "calendly")
        self.assertTrue(self.client.get("/api/status").json()["discovery"]["ok"])

    def test_workflows_are_serialized(self):
        """Two discoveries at once never overlap: the shared-file lock serializes them."""
        (self.tmp / "servers.json").write_text(json.dumps(VALID_SERVERS), encoding="utf-8")
        state = {"now": 0, "max": 0}

        async def slow(args, cwd, timeout):
            state["now"] += 1
            state["max"] = max(state["max"], state["now"])
            await asyncio.sleep(0.05)
            state["now"] -= 1
            return CommandResult(True, 0)

        runner.runner = slow

        async def go():
            files.workflow_lock = asyncio.Lock()     # bind the lock to this event loop
            transport = httpx.ASGITransport(app=main.app)
            async with httpx.AsyncClient(transport=transport, base_url="http://t") as client:
                return await asyncio.gather(*[client.post("/api/mcp/discover") for _ in range(3)])

        results = asyncio.run(go())
        self.assertTrue(all(r.status_code == 200 for r in results))
        self.assertEqual(state["max"], 1)


# 4 / 5 -------------------------------------------------------------- submission
class TestSubmission(AppTestCase):
    def form(self):
        return json.loads((ROOT / "form.json").read_text(encoding="utf-8"))

    def test_submission_writes_form_and_reads_output(self):
        (self.tmp / "output_from_llm.json").unlink()

        def pretend_workflow(args):   # what `workflow.py submit form.json` leaves behind
            self.assertEqual(args, ["submit", "form.json"])
            shutil.copy(ROOT / "output_from_llm.json", self.tmp / "output_from_llm.json")

        self.fake_runner(CommandResult(True, 0, seconds=3.0), pretend_workflow)
        response = self.client.post("/api/form/submit", json=self.form())
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(json.loads((self.tmp / "form.json").read_text(encoding="utf-8")), self.form())
        self.assertTrue((self.tmp / "output_from_llm.json").exists())
        expected_id = json.loads((self.tmp / "output_from_llm.json").read_text(encoding="utf-8"))["scenario"]["id"]
        self.assertEqual(response.json()["scenario"]["id"], expected_id)

    def test_invalid_form_is_rejected_before_anything_is_written(self):
        (self.tmp / "form.json").unlink()
        calls = self.fake_runner(CommandResult(True, 0))
        bad = self.form()
        bad["scenario"]["agents"][0]["tools"][0]["reaches"] = "nowhere"
        response = self.client.post("/api/form/submit", json=bad)
        self.assertEqual(response.status_code, 422)
        self.assertIn("nowhere", json.dumps(response.json()))
        self.assertFalse((self.tmp / "form.json").exists())
        self.assertEqual(calls, [])

    def test_catalog_tools_are_hydrated_by_the_backend(self):
        form = {"scenario": {"id": "cal", "resources": [{"id": "meetings", "name": "Meetings"}],
                             "agents": [{"name": "assistant", "description": "Books meetings",
                                         "tools": [{"name": "meetings-cancel_event", "server_id": "calendly", "reaches": "meetings"}]}]}}
        body = self.client.post("/api/form/check", json=form).json()
        self.assertTrue(body["ok"], body)

    def test_analysis_failure_is_reported(self):
        self.fake_runner(CommandResult(False, 1, "RuntimeError: Set GOOGLE_API_KEY or GEMINI_API_KEY"))
        response = self.client.post("/api/form/submit", json=self.form())
        self.assertEqual(response.status_code, 502)
        self.assertEqual(response.json()["detail"]["stage"], "analysis")

    def test_output_contract_is_unchanged(self):
        self.assertEqual(workflow.OUTPUT_FILE.name, "output_from_llm.json")
        self.assertEqual(files.ProjectPaths().output.name, "output_from_llm.json")
        self.assertEqual(set(Output.model_fields), {"scenario", "resources", "agents"})
        self.assertEqual(set(Resource.model_fields), {"id", "name", "sensitivity", "data_trust"})
        self.assertEqual(set(BlastRadius.model_fields), {"access", "reaches", "requires_human_approval", "irreversibility", "protected"})
        Output.model_validate(json.loads((ROOT / "output_from_llm.json").read_text(encoding="utf-8")))
        # Reading every analysis view leaves the file byte-for-byte identical.
        before = (self.tmp / "output_from_llm.json").read_bytes()
        self.client.get("/api/analysis/latest")
        self.client.post("/api/whatif/latest", json={"actions": [{"type": "verify_resource", "resource": "social_mentions"}]})
        self.client.post("/api/autofix/latest", json={"budget": 5, "demo": True})
        self.assertEqual((self.tmp / "output_from_llm.json").read_bytes(), before)


# 6 / 7 -------------------------------------------------------------- graph + paths
class TestGraphAndPaths(AppTestCase):
    def test_graph_adapter_carries_user_selected_protected_edges(self):
        data = json.loads((self.tmp / "sample.json").read_text(encoding="utf-8"))
        tool = next(
            tool
            for agent in data["agents"]
            if agent["name"] == "order_agent"
            for tool in agent["tools"]
            if tool["name"] == "orders.cancel_and_refund"
        )
        tool["blast_radius"]["protected"] = True

        graph = graph_adapter.build(data)
        edge = ("order_agent", "orders_db", "orders.cancel_and_refund")
        self.assertTrue(graph.edges[edge]["protected"])
        serialized = graph_adapter.serialize(graph, data)
        self.assertTrue(next(item for item in serialized["edges"] if item["id"] == "|".join(edge))["protected"])

    def test_planner_and_engine_respect_protected_edges(self):
        data = json.loads((self.tmp / "sample.json").read_text(encoding="utf-8"))
        graph = graph_builder.build_agent_graph(data)
        protected = ("order_agent", "orders_db", "orders.cancel_and_refund")
        graph.edges[protected]["protected"] = True
        removable = next(
            edge for edge in graph.edges(keys=True)
            if edge not in attack_path.PROTECTED_EDGES and not graph.edges[edge].get("protected", False)
        )

        removal_candidates = {
            tuple(candidate["change"]["edge"])
            for candidate in attack_path.candidates(graph)
            if candidate["change"]["kind"] == "delete edge"
        }
        self.assertIn(removable, removal_candidates)
        self.assertNotIn(protected, removal_candidates)

        with self.assertRaisesRegex(ValueError, "Protected Edge"):
            attack_path.apply_changes(graph, [{"kind": "delete edge", "edge": protected}])

        graph.edges[removable].pop("protected")
        modified = attack_path.apply_changes(graph, [{"kind": "delete edge", "edge": removable}])
        self.assertFalse(modified.has_edge(*removable))

    def test_parallel_edges_are_preserved(self):
        data = json.loads((self.tmp / "sample.json").read_text(encoding="utf-8"))
        graph = graph_builder.build_agent_graph(data)
        body = self.client.get("/api/analysis/sample").json()
        edges = body["graph"]["edges"]
        self.assertEqual(len(edges), graph.number_of_edges())
        self.assertEqual({(e["source"], e["target"], e["key"]) for e in edges}, set(graph.edges(keys=True)))
        pair = [e for e in edges if (e["source"], e["target"]) == ("order_agent", "orders_db")]
        self.assertEqual(sorted(e["tool"] for e in pair), ["orders.cancel_and_refund", "orders.update_order"])
        self.assertTrue(all(e["parallel_count"] == 2 for e in pair))
        self.assertEqual(sorted(e["parallel_index"] for e in pair), [0, 1])
        self.assertEqual(body["graph"]["stats"]["parallel_groups"], 2)

    def test_scores_and_order_are_faithful(self):
        for source, name in (("latest", "output_from_llm.json"), ("sample", "sample.json")):
            graph = graph_builder.build_agent_graph(json.loads((self.tmp / name).read_text(encoding="utf-8")))
            expected = [
                (attack_path.score_path(graph, path), tuple(map(tuple, path.attack_path)))
                for path in attack_path.find_paths(graph)
            ]
            paths = self.client.get(f"/api/analysis/{source}").json()["paths"]
            shown = [(p["score"], tuple((s["source"], s["target"], s["key"]) for s in p["steps"])) for p in paths]
            self.assertEqual(sorted(shown), sorted(expected))                      # same paths, same scores
            scores = [p["score"] for p in paths]
            self.assertEqual(scores, sorted(scores, reverse=True))                 # ranked worst first
            self.assertEqual([p["rank"] for p in paths], list(range(1, len(paths) + 1)))


# 8 ------------------------------------------------------------------ what-if
class TestWhatIf(AppTestCase):
    def test_protected_edges_cannot_be_removed(self):
        data = json.loads((self.tmp / "sample.json").read_text(encoding="utf-8"))
        tool = next(
            tool
            for agent in data["agents"]
            if agent["name"] == "order_agent"
            for tool in agent["tools"]
            if tool["name"] == "orders.cancel_and_refund"
        )
        tool["blast_radius"]["protected"] = True
        graph = graph_adapter.build(data)

        with self.assertRaisesRegex(what_if_adapter.WhatIfError, "Protected Edge cannot be removed"):
            what_if_adapter.apply(
                graph,
                [{"type": "remove_edge", "edge": ["order_agent", "orders_db", "orders.cancel_and_refund"]}],
            )

    def test_what_if_never_mutates_the_original(self):
        data = json.loads((self.tmp / "sample.json").read_text(encoding="utf-8"))
        original = graph_builder.build_agent_graph(data)
        snapshot = (copy.deepcopy(dict(original.nodes(data=True))), sorted(original.edges(keys=True, data=True), key=str))
        actions = [{"type": "approve_edge", "edge": ["ops_alerts", "order_agent", "ops.read_alerts"]},
                   {"type": "remove_edge", "edge": ["order_agent", "orders_db", "orders.cancel_and_refund"]},
                   {"type": "verify_resource", "resource": "customer_messages"}]
        modified = what_if_adapter.apply(original, actions)
        self.assertEqual((dict(original.nodes(data=True)), sorted(original.edges(keys=True, data=True), key=str)), snapshot)
        self.assertFalse(modified.has_edge("order_agent", "orders_db", "orders.cancel_and_refund"))
        self.assertTrue(modified.edges["ops_alerts", "order_agent", "ops.read_alerts"]["requires_human_approval"])

        file_before = (self.tmp / "sample.json").read_bytes()
        base = self.client.get("/api/analysis/sample").json()["paths"]
        cmp = self.client.post("/api/whatif/sample", json={"actions": actions}).json()
        self.assertEqual(cmp["before"]["paths"], base)
        self.assertLess(cmp["delta"]["worst_after"], cmp["delta"]["worst_before"])
        self.assertEqual(self.client.get("/api/analysis/sample").json()["paths"], base)
        self.assertEqual((self.tmp / "sample.json").read_bytes(), file_before)

    def test_bad_change_is_rejected(self):
        response = self.client.post("/api/whatif/sample", json={"actions": [{"type": "remove_edge", "edge": ["a", "b", "c"]}]})
        self.assertEqual(response.status_code, 422)


# 9 / 10 ------------------------------------------------------------- auto-fixer
class TestAutoFixer(AppTestCase):
    PLAN = {
        "steps": [{"type": "approve_edge", "edge": ["order_agent", "orders_db", "orders.cancel_and_refund"],
                   "resource": None, "category": "approve_write", "cost": 1, "worst_after": 42.0, "reason": "teammate reason"}],
        "alternatives": [{"type": "remove_edge", "edge": ["order_agent", "orders_db", "orders.cancel_and_refund"],
                          "resource": None, "category": "remove_edge", "cost": 5}],
        "total_cost": 1, "worst_before": 47.38, "worst_after": 42.0,
    }

    def test_auto_fixer_output_is_passed_through_faithfully(self):
        seen = {}

        def teammate(graph, budget, costs):
            seen.update(budget=budget, costs=costs)
            return copy.deepcopy(self.PLAN)

        auto_fixer_adapter.set_provider(teammate)
        body = self.client.post("/api/autofix/sample", json={"budget": 7}).json()
        self.assertEqual(body["provider"], "teammate")
        self.assertFalse(body["demo"])
        self.assertEqual(body["result"], self.PLAN)                    # unchanged
        self.assertEqual(seen, {"budget": 7, "costs": auto_fixer_adapter.COSTS})
        self.assertEqual(auto_fixer_adapter.COSTS, {"approve_write": 1, "approve_read": 2, "verify_resource": 3, "remove_edge": 5})
        after_edges = {e["id"]: e for e in body["comparison"]["after"]["graph"]["edges"]}
        self.assertTrue(after_edges["order_agent|orders_db|orders.cancel_and_refund"]["requires_human_approval"])

    def test_engine_planner_is_default_and_custom_provider_overrides_it(self):
        body = self.client.post("/api/autofix/sample", json={"budget": 6}).json()
        self.assertTrue(body["available"])
        self.assertEqual((body["provider"], body["demo"]), ("engine", False))
        self.assertLessEqual(body["result"]["total_cost"], 6)
        self.assertTrue(all(item["cost"] <= 6 for item in body["result"]["alternatives"]))

        # A registered provider takes precedence over the built-in engine.
        auto_fixer_adapter.set_provider(lambda g, b, c: copy.deepcopy(self.PLAN))
        real = self.client.post("/api/autofix/sample", json={"budget": 6, "demo": True}).json()
        self.assertEqual((real["provider"], real["demo"]), ("teammate", False))
        self.assertTrue(self.client.get("/api/status").json()["auto_fixer_available"])

    def test_budget_is_validated(self):
        self.assertEqual(self.client.post("/api/autofix/sample", json={"budget": -1}).status_code, 422)
        self.assertEqual(self.client.post("/api/autofix/sample", json={"budget": "lots"}).status_code, 422)


class TestPages(AppTestCase):
    def test_index_and_assets_are_served(self):
        self.assertIn("Blast-Radius Scanner", self.client.get("/").text)
        for asset in ("/static/css/app.css", "/static/js/app.js", "/static/js/graph.js",
                      "/static/js/pages/setup.js", "/static/js/pages/analysis.js"):
            self.assertEqual(self.client.get(asset).status_code, 200, asset)

    def test_status_never_returns_key_values(self):
        body = self.client.get("/api/status").json()
        self.assertIsInstance(body["analyzer_key_configured"], bool)
        self.assertNotIn("AIza", json.dumps(body))


if __name__ == "__main__":
    unittest.main()
