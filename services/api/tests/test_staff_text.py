"""Plain-English review notes and kiosk locations for the front desk (T12 Part B)."""

from __future__ import annotations

from app.safety.rules import load_rules
from app.staff.console import UNSURE_LABEL, plain_review
from app.staff.kiosks import kiosk_locations, location_name

RULES = load_rules()


def test_review_reasons_read_as_plain_english() -> None:
    assert plain_review(None, RULES) == []
    assert plain_review("priority: unsure on danger sign: the danger-sign checklist", RULES) == [
        UNSURE_LABEL
    ]
    assert UNSURE_LABEL == "Patient wasn't sure about a danger sign – please check"
    rule = RULES.rules[0]
    notes = plain_review(
        f"low confidence (top ORTHO 0.55); priority: {rule.id} (matched words); "
        "unsure on danger sign: the danger-sign checklist",
        RULES,
    )
    assert notes == [
        "AI was not sure (below 70%) – please confirm the clinic",
        f"Urgent sign: {rule.description} – please check",
        UNSURE_LABEL,
    ]
    assert plain_review("no slot booked: staff to assign a time", RULES) == [
        "No free time in this clinic – please give the patient a time"
    ]
    for reason in ("question cap reached", "fixed questionnaire: AI off", "clinic changed: x"):
        [note] = plain_review(reason, RULES)
        assert "priority" not in note and ":" not in note


def test_kiosk_locations_come_from_the_setting() -> None:
    found = kiosk_locations("kiosk-1=Main entrance, ground floor; KIOSK-2 = OPD block ;bad id=x;")
    assert found == {"kiosk-1": "Main entrance, ground floor", "kiosk-2": "OPD block"}
    assert location_name("kiosk-2", found) == "OPD block"
    assert location_name("kiosk-9", found) == "Kiosk kiosk-9"  # listed by id when not configured
    assert location_name(None, found) is None
    assert kiosk_locations("") == {}
