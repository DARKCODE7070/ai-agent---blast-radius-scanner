import asyncio
import json
import os
import sys
from pathlib import Path
from typing import Any

from dotenv import load_dotenv
from langchain_core.messages import HumanMessage, SystemMessage
from langchain_google_genai import ChatGoogleGenerativeAI

from schemas import Output

PROJECT_DIR = Path(__file__).resolve().parent


def load_user_input(path: str) -> dict[str, Any]:
    input_path = Path(path).expanduser()
    with input_path.open(encoding="utf-8") as file:
        payload = json.load(file)
    if not isinstance(payload, dict):
        raise ValueError("The input file must contain one JSON object.")
    return payload


async def analyze(path: str) -> None:
    load_dotenv(PROJECT_DIR / ".env")
    if not os.getenv("GOOGLE_API_KEY") and not os.getenv("GEMINI_API_KEY"):
        raise RuntimeError(
            "Set GOOGLE_API_KEY or GEMINI_API_KEY in the environment or project .env file."
        )

    system_prompt = (PROJECT_DIR / "system_prompt.txt").read_text(encoding="utf-8")
    user_input = load_user_input(path)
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

    print(result.model_dump_json(indent=2, exclude_none=True))


def main() -> None:
    if len(sys.argv) != 2:
        sys.exit("Usage: uv run analyze_selected_tools.py <selected-tools.json>")
    asyncio.run(analyze(sys.argv[1]))


if __name__ == "__main__":
    main()
