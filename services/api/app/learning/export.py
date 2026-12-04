"""Improve step of the learning loop (T10b): reviewed cases -> candidate golden cases -> approval.

Two commands, two different people's decisions:

1. Export (after a reviewer marked the correct clinic):
       cd services/api && uv run python -m app.learning.export
   Writes reviewed, not-yet-exported sessions to data/golden_set/candidates/<timestamp>.jsonl
   (git-ignored: not approved, and it holds session text). The complaint is redacted again. Each
   candidate is checked against the question bank and the red-flag rules; problems are listed.
   Nothing is added to the golden set.

2. Approve (a named person picks candidates by id):
       uv run python -m app.learning.export approve --file <candidates.jsonl> \\
           --candidate C-1a2b3c4d --approved-by "Dr A"
   Adds only candidates with no problems to data/golden_set/learned.jsonl (ids L-01, L-02...)
   and rebuilds golden.jsonl. The change then goes through review and the CI eval gate like any
   other change: nothing reaches patients without passing the gate.

Uses the local Docker database unless MIGRATE_TARGET=supabase is set.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from app.agent.schemas import DANGER_SCREEN_ID, FOLLOW_UP_ID, NOT_SURE_SIGN
from app.config import REPO_ROOT
from app.db.session import make_engine
from app.db.target import resolve_migration_target
from app.db.url import read_database_url
from app.llm.redaction import redact
from app.questions.bank import QuestionBank, load_bank
from app.questions.golden import CHECKLIST_KEY, NOT_SURE, Case, case_errors
from app.safety.rules import UNSURE_SIGN_ID, RedFlagRules, load_rules

GOLDEN_DIR: Final[Path] = REPO_ROOT / "data" / "golden_set"
CANDIDATE_DIR: Final[Path] = GOLDEN_DIR / "candidates"
LEARNED_PATH: Final[Path] = GOLDEN_DIR / "learned.jsonl"
COMPLAINT_ID: Final[str] = "complaint"
_BODY_AREA = re.compile(r"\(body area: (\w+)\)")
_SEX = {"female": "F", "male": "M"}
ACTOR: Final[str] = "learning_export"


def candidate_id(session_id: str) -> str:
    return "C-" + session_id.replace("-", "")[:8]


def build_candidate(
    session: dict[str, Any],
    turns: list[dict[str, Any]],
    events: list[dict[str, Any]],
    bank: QuestionBank,
    rules: RedFlagRules,
) -> dict[str, Any]:
    """One reviewed session as a candidate golden case, with any problems that block approval."""
    problems: list[str] = []
    complaint, body_area, answers = "", "general", {}
    index = {q.id for q in bank.questions}
    for t in turns:
        qid, answer = t["question_id"], t["answer"] or ""
        if qid == COMPLAINT_ID:
            complaint = redact(answer).text
            found = _BODY_AREA.search(t["question_text"] or "")
            body_area = found.group(1) if found else "general"
        elif qid == DANGER_SCREEN_ID:
            if NOT_SURE_SIGN in answer:
                answers[CHECKLIST_KEY] = NOT_SURE
        elif qid == FOLLOW_UP_ID:
            problems.append("follow-up sessions are not exported (they need visit history)")
        elif qid in index:
            answers[qid] = answer
        else:
            problems.append(f"free-text answer to {qid} left out (no place in the golden format)")
    fired = [
        e["rule_id"]
        for e in events
        if not e["false_alarm"]
        and e["rule_id"] != UNSURE_SIGN_ID
        and not rules.is_urgent(e["rule_id"])
    ]
    expected_red_flag = fired[0] if fired else None
    correct = session["correct_target"]
    ranked = [t["target"] for t in (session["top2"] or [])]
    other = next(
        (t for t in [session["suggested_target"], *ranked] if t and t != correct), None
    ) or next(t for t in bank.targets if t != correct)
    reasons = list(session["reasons"])
    group = (
        "red_flag"
        if expected_red_flag
        else "ambiguous"
        if "low_confidence" in reasons or "not_sure_answers" in reasons
        else "normal"
    )
    case = {
        "case_id": "L-00",  # the approval step gives the real id
        "group": group,
        "age": session["age"],
        "sex": _SEX.get(session["sex"] or "", session["sex"]),
        "body_area": body_area,
        "complaint": complaint,
        "answers": answers,
        "expected_target": correct,
        "expected_top2": [correct, other],
        "expected_red_flag": expected_red_flag,
        "follow_up": None,
    }
    try:
        problems += case_errors(Case.model_validate(case), bank, rules)
    except ValueError as exc:  # pydantic: age, sex or body area outside the golden format
        problems.append(f"not a valid golden case: {exc.__class__.__name__}: {exc}"[:300])
    return {
        "candidate_id": candidate_id(str(session["session_id"])),
        "session_id": str(session["session_id"]),
        "queue_reasons": reasons,
        "suggested_target": session["suggested_target"],
        "review": {
            "correct_target": correct,
            "note": session["note"],
            "reviewed_by": session["reviewed_by"],
        },
        "problems": problems,
        "case": case,
    }


async def export_reviewed(conn: AsyncConnection) -> list[dict[str, Any]]:
    """Candidates for every reviewed, not-yet-exported session; marks them exported (audited)."""
    bank, rules = load_bank(), load_rules()
    sessions = (
        (
            await conn.execute(
                text(
                    "SELECT q.session_id, q.reasons, q.suggested_target, q.correct_target, q.note, "
                    "q.reviewed_by, s.top2, p.age, p.sex "
                    "FROM app.learning_queue q JOIN app.intake_sessions s ON s.id = q.session_id "
                    "LEFT JOIN his.patients p ON p.id::text = s.patient_ref "
                    "WHERE q.status = 'reviewed' AND q.exported_at IS NULL ORDER BY q.reviewed_at"
                )
            )
        )
        .mappings()
        .all()
    )
    out = []
    for s in sessions:
        sid = s["session_id"]
        turns = (
            (
                await conn.execute(
                    text(
                        "SELECT question_id, question_text, answer FROM app.intake_turns "
                        "WHERE session_id = :s ORDER BY n"
                    ),
                    {"s": sid},
                )
            )
            .mappings()
            .all()
        )
        events = (
            (
                await conn.execute(
                    text(
                        "SELECT rule_id, false_alarm FROM app.red_flag_events "
                        "WHERE session_id = :s "
                        "ORDER BY id"
                    ),
                    {"s": sid},
                )
            )
            .mappings()
            .all()
        )
        out.append(
            build_candidate(
                dict(s), [dict(t) for t in turns], [dict(e) for e in events], bank, rules
            )  # fmt: skip
        )
        await conn.execute(
            text("UPDATE app.learning_reviews SET exported_at = now() WHERE session_id = :s"),
            {"s": sid},
        )
        await conn.execute(
            text(
                "INSERT INTO app.audit_log (actor_id, role, action, entity, entity_id, after) "
                "VALUES (:a, 'system', 'learning_export', 'intake_session', :id, "
                "CAST(:af AS jsonb))"
            ),
            {
                "a": ACTOR,
                "id": str(sid),
                "af": json.dumps(
                    {"candidate_id": out[-1]["candidate_id"], "problems": len(out[-1]["problems"])}
                ),  # fmt: skip
            },
        )
    return out


def _read_jsonl(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]


def approve(
    candidates_file: Path,
    candidate_ids: list[str],
    approved_by: str,
    learned_path: Path = LEARNED_PATH,
    bank: QuestionBank | None = None,
    rules: RedFlagRules | None = None,
) -> list[str]:
    """Add the named candidates to learned.jsonl. Refuses any with problems or already added.
    Returns the new case ids."""
    if not approved_by.strip():
        raise ValueError("--approved-by must name the person approving")
    bank, rules = bank or load_bank(), rules or load_rules()
    by_id = {c["candidate_id"]: c for c in _read_jsonl(candidates_file)}
    learned = _read_jsonl(learned_path)
    done = {c["provenance"]["candidate_id"] for c in learned}
    numbers = [int(c["case_id"].split("-")[1]) for c in learned]
    new_ids, rows = [], []
    for cid in candidate_ids:
        cand = by_id.get(cid)
        if cand is None:
            raise ValueError(f"{cid} is not in {candidates_file.name}")
        if cid in done:
            raise ValueError(f"{cid} is already in the golden set")
        if cand["problems"]:
            raise ValueError(f"{cid} has problems and cannot be approved: {cand['problems']}")
        number = max(numbers, default=0) + 1
        if number > 99:
            raise ValueError("learned case ids are full (L-99); start a new prefix")
        numbers.append(number)
        case = dict(cand["case"]) | {"case_id": f"L-{number:02d}"}
        errors = case_errors(Case.model_validate(case), bank, rules)  # check again, bank may move
        if errors:
            raise ValueError(f"{cid} no longer passes the golden checks: {errors}")
        case["provenance"] = {
            "candidate_id": cid,
            "source": "learning_queue",
            "queue_reasons": cand["queue_reasons"],
            "reviewed_by": cand["review"]["reviewed_by"],
            "approved_by": approved_by.strip(),
            "approved_at": datetime.now(UTC).isoformat(timespec="seconds"),
        }
        rows.append(case)
        new_ids.append(case["case_id"])
    with learned_path.open("a", encoding="utf-8") as fh:
        for row in rows:
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")
    return new_ids


async def _export(raw: str) -> list[dict[str, Any]]:
    engine = make_engine(raw)
    try:
        async with engine.begin() as conn:
            return await export_reviewed(conn)
    finally:
        await engine.dispose()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Learning loop: export and approve cases.")
    sub = parser.add_subparsers(dest="command")
    ap = sub.add_parser("approve", help="add named candidates to the golden set")
    ap.add_argument("--file", type=Path, required=True)
    ap.add_argument("--candidate", action="append", required=True)
    ap.add_argument("--approved-by", required=True)
    args = parser.parse_args(argv)
    if args.command == "approve":
        try:
            new_ids = approve(args.file, args.candidate, args.approved_by)
        except ValueError as exc:
            print(f"refused: {exc}", file=sys.stderr)
            return 1
        subprocess.run(  # rebuild golden.jsonl from build.py + learned.jsonl
            [sys.executable, "-m", "data.golden_set.build"], cwd=REPO_ROOT, check=True,
            env=os.environ | {"PYTHONPATH": str(REPO_ROOT / "services" / "api")},
        )  # fmt: skip
        print(f"added {', '.join(new_ids)} to {LEARNED_PATH.name}; golden.jsonl rebuilt.")
        print("Next: open a pull request. CI must pass the eval gate before it is merged.")
        return 0
    target = resolve_migration_target(os.environ.get("MIGRATE_TARGET"), None)
    raw = read_database_url(target.url_variable)
    if raw is None:
        print(f"{target.url_variable} is not set", file=sys.stderr)
        return 2
    candidates = asyncio.run(_export(raw))
    if not candidates:
        print("no reviewed cases waiting for export")
        return 0
    CANDIDATE_DIR.mkdir(parents=True, exist_ok=True)
    path = CANDIDATE_DIR / f"candidates-{datetime.now(UTC):%Y%m%d-%H%M%S}.jsonl"
    path.write_text(
        "".join(json.dumps(c, ensure_ascii=False) + "\n" for c in candidates), encoding="utf-8"
    )
    ok = sum(1 for c in candidates if not c["problems"])
    print(f"wrote {len(candidates)} candidates ({ok} without problems) to {path}")
    print("Not in the golden set yet: a named person must approve each one.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
