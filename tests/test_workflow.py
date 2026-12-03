import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from pydantic import ValidationError

from schemas import ToolCatalog
from remote_client_simple import (
    input_schema_from_tool,
    scan_servers,
    type_hints_from_annotations,
)
from workflow import build_intermediate, discover_tools, register_servers


class WorkflowTests(unittest.TestCase):
    def test_register_servers_validates_and_merges_configs(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            servers_path = root / "servers.json"
            incoming_path = root / "incoming.json"
            servers_path.write_text(
                json.dumps({
                    "mcpServers": {
                        "existing": {
                            "transport": "http",
                            "url": "https://existing.example/mcp",
                        }
                    }
                }),
                encoding="utf-8",
            )
            incoming_path.write_text(
                json.dumps({
                    "mcpServers": {
                        "new-server": {
                            "transport": "streamable_http",
                            "url": "https://new.example/mcp",
                        }
                    }
                }),
                encoding="utf-8",
            )

            registered = register_servers(incoming_path, servers_path)
            saved = json.loads(servers_path.read_text(encoding="utf-8"))

            self.assertEqual(
                set(registered.mcp_servers),
                {"existing", "new-server"},
            )
            self.assertEqual(set(saved["mcpServers"]), {"existing", "new-server"})
            self.assertEqual(
                saved["mcpServers"]["new-server"]["transport"],
                "streamable_http",
            )

    def test_register_servers_rejects_invalid_transport_without_writing(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            incoming_path = root / "incoming.json"
            servers_path = root / "servers.json"
            incoming_path.write_text(
                json.dumps({
                    "mcpServers": {
                        "bad-server": {
                            "transport": "stdio",
                            "url": "https://example.com/mcp",
                        }
                    }
                }),
                encoding="utf-8",
            )

            with self.assertRaises(ValidationError):
                register_servers(incoming_path, servers_path)
            self.assertFalse(servers_path.exists())

    def test_build_intermediate_fills_metadata_and_hides_server_id(self):
        catalog = ToolCatalog.model_validate({
            "mcpServers": {
                "calendar": {
                    "tools": [{
                        "name": "calendar.list_events",
                        "description": "List calendar events.",
                        "inputSchema": {"type": "object", "properties": {"limit": {"type": "integer"}}},
                        "type_hints": {"readOnlyHint": True},
                    }],
                    "resources": [],
                }
            }
        })
        form_payload = {
            "scenario": {
                "id": "test_scenario",
                "resources": [{"id": "calendar_data", "name": "Calendar data"}],
                "agents": [{
                    "name": "assistant",
                    "description": "Reads calendar data.",
                    "tools": [{
                        "server_id": "calendar",
                        "name": "calendar.list_events",
                        "reaches": "calendar_data",
                        "scopes": ["calendar:read"],
                        "protected": True,
                    }],
                }],
            }
        }

        result = build_intermediate(form_payload, catalog)
        tool = result["scenario"]["agents"][0]["tools"][0]

        self.assertEqual(tool["description"], "List calendar events.")
        self.assertEqual(tool["inputSchema"]["properties"]["limit"]["type"], "integer")
        self.assertEqual(tool["type_hints"], {"readOnlyHint": True})
        self.assertEqual(tool["scopes"], ["calendar:read"])
        self.assertTrue(tool["protected"])
        self.assertNotIn("server_id", tool)

    def test_duplicate_tool_names_require_server_id(self):
        catalog = ToolCatalog.model_validate({
            "mcpServers": {
                "one": {"tools": [{"name": "same.tool", "description": "First"}], "resources": []},
                "two": {"tools": [{"name": "same.tool", "description": "Second"}], "resources": []},
            }
        })
        form_payload = {
            "scenario": {
                "id": "test_scenario",
                "resources": [{"id": "resource", "name": "Resource"}],
                "agents": [{
                    "name": "assistant",
                    "description": "Uses a tool.",
                    "tools": [{
                        "name": "same.tool",
                        "reaches": "resource",
                    }],
                }],
            }
        }

        with self.assertRaisesRegex(ValueError, "include server_id"):
            build_intermediate(form_payload, catalog)

    def test_type_hints_keep_mcp_field_names(self):
        from mcp.types import ToolAnnotations

        annotations = ToolAnnotations(
            readOnlyHint=True,
            destructiveHint=False,
            idempotentHint=True,
            openWorldHint=False,
        )

        self.assertEqual(
            type_hints_from_annotations(annotations),
            {
                "readOnlyHint": True,
                "destructiveHint": False,
                "idempotentHint": True,
                "openWorldHint": False,
            },
        )

    def test_empty_input_schema_is_not_treated_as_missing(self):
        tool = SimpleNamespace(
            inputSchema={},
            input_schema={"type": "object"},
        )

        self.assertEqual(input_schema_from_tool(tool), {})


class ScannerWorkflowTests(unittest.IsolatedAsyncioTestCase):
    async def test_discover_registers_config_before_scanning(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            incoming_path = root / "incoming.json"
            servers_path = root / "servers.json"
            incoming_path.write_text(
                json.dumps({
                    "mcpServers": {
                        "calendar": {
                            "transport": "http",
                            "url": "https://calendar.example/mcp",
                        }
                    }
                }),
                encoding="utf-8",
            )
            expected_catalog = {"mcpServers": {"calendar": {"tools": [], "resources": []}}}

            async def scan_saved_config(path, output_dir):
                saved = json.loads(Path(path).read_text(encoding="utf-8"))
                self.assertIn("calendar", saved["mcpServers"])
                self.assertEqual(Path(output_dir), root)
                return expected_catalog

            with patch("workflow.scan_servers", new=scan_saved_config):
                catalog = await discover_tools(incoming_path, servers_path, root)

            self.assertEqual(catalog, expected_catalog)

    async def test_scan_servers_writes_per_server_and_combined_catalogs(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            servers_path = root / "servers.json"
            servers_path.write_text(
                json.dumps({
                    "mcpServers": {
                        "calendar": {
                            "transport": "http",
                            "url": "https://calendar.example/mcp",
                        }
                    }
                }),
                encoding="utf-8",
            )
            result = {
                "tools": [{
                    "name": "calendar.list_events",
                    "description": "List events.",
                    "inputSchema": {"type": "object"},
                    "annotations": {"readOnlyHint": True},
                    "type_hints": {"readOnlyHint": True},
                }],
                "resources": [],
            }

            with patch("remote_client_simple.scan", new=AsyncMock(return_value=result)):
                catalog = await scan_servers(servers_path, root)

            self.assertEqual(
                json.loads((root / "calendar_tools.json").read_text(encoding="utf-8")),
                result,
            )
            self.assertEqual(
                json.loads((root / "tool_catalog.json").read_text(encoding="utf-8")),
                catalog,
            )
            self.assertEqual(
                catalog["mcpServers"]["calendar"]["tools"][0]["type_hints"],
                {"readOnlyHint": True},
            )


if __name__ == "__main__":
    unittest.main()
