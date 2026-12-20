"""Small real-model grounding smoke test over local FortiOS source pages."""

import argparse
import asyncio
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.core.config import get_settings  # noqa: E402
from app.rag.parsers.pdf import parse_pdf  # noqa: E402
from app.services.chat import get_chat_model  # noqa: E402
from app.services.grounding import INSUFFICIENT, grounded_answer  # noqa: E402


async def main(folder: Path, output: Path, only: str | None = None) -> None:
    model = get_chat_model(get_settings())
    probes = [
        (
            "Which protocols are recommended to set FortiGate system time?",
            "FortiOS-8.0.0-Best_Practices.pdf",
            9,
            ["NTP", "PTP"],
        ),
        (
            "What outgoing UDP ports are used by NetFlow and sFlow collectors?",
            "FortiOS-8.0.0-Ports.pdf",
            6,
            ["2055", "6343"],
        ),
    ]
    probes.append(
        (
            "What is the approved procedure for imaginary error XYZ-999?",
            "FortiOS-8.0.0-Ports.pdf",
            6,
            [],
        )
    )
    if only == "unsupported":
        probes = probes[-1:]
    rows = []
    for question, file, page, facts in probes:
        text = parse_pdf(folder / "firewall" / file)[page - 1].text
        calls = []
        answer = await grounded_answer(model, question, {"p1": text}, calls)
        row = {
            "question": question,
            "source_page": page,
            "answer": answer,
            "facts_present": (
                all(f.casefold() in answer.casefold() for f in facts)
                if facts
                else answer == INSUFFICIENT
            ),
            "calls": calls,
        }
        rows.append(row)
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(json.dumps(rows, indent=2), encoding="utf-8")
        print(json.dumps(row), flush=True)
    assert await grounded_answer(model, "XYZ-999 procedure?", {}, []) == INSUFFICIENT


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("documents", type=Path)
    parser.add_argument(
        "--output",
        type=Path,
        default=Path("tests/evaluation/reports/grounding_smoke.json"),
    )
    parser.add_argument("--only", choices=["unsupported"])
    args = parser.parse_args()
    asyncio.run(main(args.documents, args.output, args.only))
