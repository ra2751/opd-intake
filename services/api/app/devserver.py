"""Local API for frontend work (T11): the real intake API and simulated HIS on one port.

    cd services/api && uv run python -m app.devserver            # scripted AI stand-in, no cost
    cd services/api && uv run python -m app.devserver --real     # real providers (paid)

The default replaces the LLM with a scripted stand-in so the kiosk can be built and tested
end to end without paid calls: it asks the first question the bank offers and stops after two
answers, picking a clinic from simple words in the complaint. It is NOT the AI and its routing is
not measured; the eval suite measures the real model. Everything else is the real code path:
red-flag rules, the danger-sign checklist, the follow-up shortcut, summaries and booking.

Demo patients and today's slots are seeded first (app/agent/demo.py; existing patients use OTP
123456). Every session is marked as test traffic (left out of the learning queue and panels).
Local database only (RUNTIME_DATABASE_URL from `make runtime-role`).
"""

from __future__ import annotations

import argparse
import asyncio
import json
import re
from typing import Any, Final

import uvicorn

from app.agent.demo import (
    ScriptedLLM,
    probs_json,
    real_gateway_factory,
    scripted_gateway_factory,
    seed,
)
from app.agent.schemas import DANGER_SCREEN_ID
from app.config import read_env
from app.db.session import runtime_database_url
from app.main import create_app

# Words in the complaint -> clinic, for the stand-in only. First match wins.
_WORDS: Final[tuple[tuple[str, str], ...]] = (
    (r"chest|heart|palpitat|breath", "CARDIO"),
    (r"face|speech|slurred|droop", "NEURO_STROKE"),
    (r"\bfits?\b|seizure|blackout", "NEURO_EPILEPSY"),
    (r"tremor|shaking|stiff", "NEURO_MOVEMENT"),
    (r"headache|migraine", "NEURO_HEADACHE"),
    (r"numb|tingl|weak", "NEURO_NEUROMUSCULAR"),
    (r"knee|shoulder|ankle|back|hip|joint|wrist|fracture|sprain", "ORTHO"),
)


def stand_in(model: str, kind: str, payload: dict[str, Any]) -> str:
    complaint = str(payload.get("complaint") or "").lower()
    target = next((t for pattern, t in _WORDS if re.search(pattern, complaint)), "GM")
    second = "GM" if target != "GM" else "CARDIO"
    chief = " ".join(complaint.split()[:8]).rstrip(".,") or "complaint"
    if kind == "summary":
        return json.dumps({"chief_complaint": chief})
    answered = [a for a in payload["answers"] if a["question_id"] != DANGER_SCREEN_ID]
    offered = [c["id"] for c in payload["candidate_questions"]]
    if len(answered) >= 2 or not offered:
        return json.dumps(
            {
                "question_id": "",
                "target_probs": probs_json({target: 0.84, second: 0.1}),
                "stop": True,
                "chief_complaint": chief,
            }
        )
    return json.dumps(
        {
            "question_id": offered[0],
            "target_probs": probs_json({target: 0.5, second: 0.3}),
            "stop": False,
            "chief_complaint": "",
        }
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Local intake API for frontend work.")
    parser.add_argument("--real", action="store_true", help="real LLM providers (paid)")
    parser.add_argument("--port", type=int, default=8000)
    args = parser.parse_args(argv)
    owner = read_env("TEST_DATABASE_URL")
    if owner is None:
        print("TEST_DATABASE_URL is not set")
        return 2
    asyncio.run(seed(owner))
    factory = real_gateway_factory if args.real else scripted_gateway_factory(ScriptedLLM(stand_in))
    base = f"http://127.0.0.1:{args.port}"
    app = create_app(
        runtime_database_url(), his_base_url=base, gateway_factory=factory,
        test_traffic=True,
    )  # fmt: skip
    print(f"API on {base} ({'REAL providers, paid' if args.real else 'scripted stand-in'})")
    uvicorn.run(app, host="127.0.0.1", port=args.port, log_level="warning")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
