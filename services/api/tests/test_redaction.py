"""PII redaction: Presidio pattern recognisers and known-PII deny-lists."""

import pytest

from app.llm.prompts import load_prompt
from app.llm.redaction import KnownPII, redact


@pytest.mark.parametrize(
    "phone_text",
    ["9845012345", "98450 12345", "98450-12345", "+91 98450 12345", "+919845012345", "09845012345"],
)
def test_indian_mobile_numbers_are_redacted(phone_text: str) -> None:
    result = redact(f"call me on {phone_text} please")
    assert result.text == "call me on [PHONE] please"
    assert result.entities == ("PHONE_NUMBER",)


def test_email_and_id_number_are_redacted() -> None:
    result = redact("mail ravi.k@example.com, aadhaar 1234 5678 9012")
    assert "example.com" not in result.text and "9012" not in result.text
    assert "[EMAIL]" in result.text and "[ID]" in result.text


def test_known_name_parts_are_redacted_case_insensitively() -> None:
    pii = KnownPII(name="Lakshmi Devi Rao")
    result = redact("LAKSHMI says Devi Rao had fever; lakshmi rao", pii)
    lowered = result.text.lower()
    assert "lakshmi" not in lowered and "devi" not in lowered and "rao" not in lowered
    assert "fever" in result.text


def test_known_locality_is_redacted() -> None:
    result = redact("I live in Jayanagar 4th block", KnownPII(locality="Jayanagar"))
    assert "Jayanagar" not in result.text and "[PLACE]" in result.text


def test_known_phone_is_redacted_in_any_spacing() -> None:
    result = redact("my number is 98 45 01 23 45", KnownPII(phone="+919845012345"))
    assert "45" not in result.text.replace("[PHONE]", "")


def test_age_duration_and_symptoms_are_kept() -> None:
    text = "age 45, chest pain for 2 days, BP 140/90, temperature 101"
    assert redact(text).text == text


def test_name_parts_shorter_than_three_letters_are_not_used() -> None:
    # A two-letter part such as "Al" would wipe out ordinary words; the full name still matches.
    result = redact("Al Khan has pain in all joints", KnownPII(name="Al Khan"))
    assert "Khan" not in result.text
    assert "all joints" in result.text


def test_prompt_files_are_versioned() -> None:
    prompt = load_prompt("smoke", 1)
    assert prompt.id == "smoke.v1" and prompt.text
    with pytest.raises(ValueError):
        load_prompt("../secrets", 1)
    with pytest.raises(FileNotFoundError):
        load_prompt("smoke", 99)
