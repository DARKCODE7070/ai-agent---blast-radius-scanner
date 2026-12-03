import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from agent import analyze
from schemas import Output


class FakeStructuredLLM:
    def __init__(self, result: Output):
        self.result = result

    async def ainvoke(self, messages):
        return self.result


class FakeLLM:
    def __init__(self, result: Output):
        self.result = result

    def with_structured_output(self, output_schema):
        return FakeStructuredLLM(self.result)


class AgentTests(unittest.IsolatedAsyncioTestCase):
    async def test_analyze_saves_validated_output_to_requested_path(self):
        result = Output.model_validate({
            "scenario": {
                "id": "test_scenario",
                "title": "Test",
                "risk_tier": "low",
                "description": "A test scenario.",
            },
            "resources": [{"id": "calendar_data", "name": "Calendar data", "sensitivity": 2, "data_trust": "verified"}],
            "agents": [{
                "name": "assistant",
                "description": "Reads calendar data.",
                "tools": [{
                    "name": "calendar.list_events",
                    "description": "List calendar events.",
                    "inputSchema": {"type": "object"},
                    "blast_radius": {
                        "access": "read",
                        "reaches": "calendar_data",
                        "requires_human_approval": False,
                        "irreversibility": 1,
                    },
                }],
            }],
        })

        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            input_path = root / "intermediate.json"
            output_path = root / "output_from_llm.json"
            input_path.write_text(
                json.dumps({
                    "scenario": {
                        "id": "test_scenario",
                        "resources": [{"id": "calendar_data", "name": "Calendar data"}],
                        "agents": [{
                            "name": "assistant",
                            "description": "Reads calendar data.",
                            "tools": [{
                                "name": "calendar.list_events",
                                "description": "List calendar events.",
                                "inputSchema": {"type": "object"},
                                "reaches": "calendar_data",
                                "protected": True,
                            }],
                        }],
                    }
                }),
                encoding="utf-8",
            )

            with (
                patch("agent.load_dotenv"),
                patch("agent.ChatGoogleGenerativeAI", return_value=FakeLLM(result)),
                patch.dict(os.environ, {"GOOGLE_API_KEY": "test-key"}),
            ):
                returned = await analyze(input_path, output_path)

            saved = json.loads(output_path.read_text(encoding="utf-8"))
            self.assertTrue(returned.agents[0].tools[0].blast_radius.protected)
            self.assertEqual(returned, result)
            self.assertEqual(saved, json.loads(result.model_dump_json(exclude_none=True)))


if __name__ == "__main__":
    unittest.main()
