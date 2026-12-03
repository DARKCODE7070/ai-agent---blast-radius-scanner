import asyncio
import json
import os
import sys
from pathlib import Path
from typing import Any

from dotenv import load_dotenv
from langchain_core.messages import HumanMessage, SystemMessage
from langchain_google_genai import ChatGoogleGenerativeAI

from schemas import IntermediateInput, Output

PROJECT_DIR = Path(__file__).resolve().parent


def _preserve_protected_edges(user_input: dict[str, Any], result: Output) -> None:
    input_agents = user_input["scenario"]["agents"]
    if len(input_agents) != len(result.agents):
        raise ValueError("The analyzer changed the agent list; cannot preserve essential edges.")

    for input_agent, output_agent in zip(input_agents, result.agents, strict=True):
        if input_agent["name"] != output_agent.name:
            raise ValueError("The analyzer changed an agent name; cannot preserve essential edges.")
        input_tools = input_agent["tools"]
        if len(input_tools) != len(output_agent.tools):
            raise ValueError(
                f"The analyzer changed the tools for {output_agent.name}; "
                "cannot preserve essential edges."
            )
        for input_tool, output_tool in zip(input_tools, output_agent.tools, strict=True):
            if (
                input_tool["name"] != output_tool.name
                or input_tool["reaches"] != output_tool.blast_radius.reaches
            ):
                raise ValueError(
                    f"The analyzer changed a tool edge for {output_agent.name}; "
                    "cannot preserve essential edges."
                )
            output_tool.blast_radius.protected = bool(input_tool.get("protected", False))


def load_user_input(path: str | Path) -> dict[str, Any]:
    input_path = Path(path).expanduser()
    with input_path.open(encoding="utf-8") as file:
        payload = json.load(file)
    if not isinstance(payload, dict):
        raise ValueError("The input file must contain one JSON object.")
    validated = IntermediateInput.model_validate(payload)
    for agent in validated.scenario.agents:
        for tool in agent.tools:
            if tool.description is None:
                raise ValueError(f"{agent.name}/{tool.name} is missing a description.")
            if tool.inputSchema is None:
                raise ValueError(f"{agent.name}/{tool.name} is missing inputSchema.")
    return validated.model_dump(mode="json", exclude_none=True)


async def analyze(
    input_path: str | Path = PROJECT_DIR / "intermediate.json",
    output_path: str | Path = PROJECT_DIR / "output_from_llm.json",
) -> Output:
    user_input = load_user_input(input_path)
    load_dotenv(PROJECT_DIR / ".env")
    if not os.getenv("GOOGLE_API_KEY") and not os.getenv("GEMINI_API_KEY"):
        raise RuntimeError(
            "Set GOOGLE_API_KEY or GEMINI_API_KEY in the environment or project .env file."
        )

    system_prompt = (PROJECT_DIR / "system_prompt.txt").read_text(encoding="utf-8")
    model_name = os.getenv("GOOGLE_MODEL", "gemini-3.5-flash-lite")

    llm = ChatGoogleGenerativeAI(model=model_name, temperature=0)
    structured_llm = llm.with_structured_output(Output)
    result = await structured_llm.ainvoke(
        [
            SystemMessage(content=system_prompt),
            HumanMessage(content=json.dumps(user_input, ensure_ascii=False)),
        ]
    )
    if not isinstance(result, Output):
        raise TypeError(f"Expected an Output model, received {type(result).__name__}.")
    _preserve_protected_edges(user_input, result)

    output_file = Path(output_path).expanduser()
    output_file.write_text(
        result.model_dump_json(indent=2, exclude_none=True),
        encoding="utf-8",
    )
    return result


def main() -> None:
    if len(sys.argv) > 3:
        sys.exit("Usage: uv run agent.py [intermediate.json] [output_from_llm.json]")
    input_path = sys.argv[1] if len(sys.argv) >= 2 else PROJECT_DIR / "intermediate.json"
    output_path = sys.argv[2] if len(sys.argv) == 3 else PROJECT_DIR / "output_from_llm.json"
    asyncio.run(analyze(input_path, output_path))


if __name__ == "__main__":
    main()
