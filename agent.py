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
