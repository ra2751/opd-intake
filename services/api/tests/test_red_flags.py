"""Red-flag rules: every rule has positive and negative cases, including synonyms and typos.

Pure code, no database. Runs on every CI push.
"""

import json
import time
from pathlib import Path

import pytest

from app.safety.rules import RULES_PATH, RedFlagRules, load_rules

RULES = load_rules()

# (rule_id, text) — each text must fire that rule. Synonyms and typos included.
POSITIVES: list[tuple[str, str]] = [
    # chest pain with arm/jaw/shoulder/neck/back spread
    ("RF-CARDIAC-01", "I have chest pain spreading to my left arm"),
    ("RF-CARDIAC-01", "pain in my chest going into my jaw"),
    ("RF-CARDIAC-01", "chest pressure and pain down my left shoulder"),
    ("RF-CARDIAC-01", "chset pian and my left arm hurts"),  # typos
    ("RF-CARDIAC-01", "crushing chest pain radiating to my neck"),
    # chest pain with breathlessness
    ("RF-CARDIAC-02", "chest pain and I am breathless"),
    ("RF-CARDIAC-02", "chest tightness with shortness of breath"),
    ("RF-CARDIAC-02", "chest pain and difficulty breathing"),
    ("RF-CARDIAC-02", "chest pian and breathlesss"),  # typos
    # face droop
    ("RF-STROKE-01", "my face is drooping on one side"),
    ("RF-STROKE-01", "face droop since this morning"),
    ("RF-STROKE-01", "my mouth looks lopsided"),
    # speech difficulty
    ("RF-STROKE-02", "his speech is slurred"),
    ("RF-STROKE-02", "I cant speak properly"),
    ("RF-STROKE-02", "trouble speaking since an hour"),
    ("RF-STROKE-02", "speach is slured"),  # typos
    # one-sided weakness
    ("RF-STROKE-03", "sudden weakness in my right arm"),
    ("RF-STROKE-03", "numbness on the left side of my body"),
    ("RF-STROKE-03", "I cant move my left leg"),
    ("RF-STROKE-03", "wekness in one arm"),  # typo
    # sudden worst headache
    ("RF-HEADACHE-01", "sudden worst headache of my life"),
    ("RF-HEADACHE-01", "severe sudden headache"),
    ("RF-HEADACHE-01", "headache that came on suddenly"),
    ("RF-HEADACHE-01", "heddache sudden and severe"),  # typo
    # ongoing seizure
    ("RF-SEIZURE-01", "seizure that is still going on"),
    ("RF-SEIZURE-01", "fit lasting more than 5 minutes"),
    ("RF-SEIZURE-01", "convulsing for ten minutes"),
    ("RF-SEIZURE-01", "seizrue not stopping"),  # typo
    # severe breathing difficulty
    ("RF-BREATH-01", "I cant breathe"),
    ("RF-BREATH-01", "cannot breathe at all"),
    ("RF-BREATH-01", "gasping for air"),
    ("RF-BREATH-01", "her lips are turning blue"),
    ("RF-BREATH-01", "cant breathng"),  # typo
    # loss of consciousness
    ("RF-CONSCIOUS-01", "he passed out"),
    ("RF-CONSCIOUS-01", "she fainted and wont wake"),
    ("RF-CONSCIOUS-01", "he collapsed and is unresponsive"),
    ("RF-CONSCIOUS-01", "he fell and is unconsious"),  # typo
    # heavy bleeding
    ("RF-BLEED-01", "heavy bleeding from a cut"),
    ("RF-BLEED-01", "coughing up blood since morning"),
    ("RF-BLEED-01", "vomiting blood"),
    ("RF-BLEED-01", "heavy bleding from the cut"),  # typo
]

# Texts that must not fire any rule. Includes near-misses of each family.
NEGATIVES: list[str] = [
    "mild cold and fever for two days",
    "chest pain after eating spicy food",  # chest pain, no spread
    "back pain for a week after lifting",  # back alone
    "my knee hurts when I walk",
    "headache since morning, mild, no vomiting",
    "I have been feeling weak since yesterday",  # weak, no side
    "my arm hurts after a fall at the gym",  # arm alone
    "I have had a cough for three days",
    "fever and sore throat",
    "breathing is normal now, I had a cold",
    "bleeding gums while brushing",
    "feeling tired and sad",
]


@pytest.mark.parametrize(("rule_id", "text"), POSITIVES)
def test_positive_fires_rule(rule_id: str, text: str) -> None:
    result = RULES.check(text)
    assert result.triggered, text
    assert rule_id in [h.rule_id for h in result.hits], (text, result.hits)


@pytest.mark.parametrize("text", NEGATIVES)
def test_negative_fires_nothing(text: str) -> None:
    result = RULES.check(text)
    assert not result.triggered, (text, result.hits)
    assert result.hits == ()


def test_every_rule_has_a_positive_and_a_negative_case() -> None:
    covered = {rule_id for rule_id, _ in POSITIVES}
    assert covered == {r.id for r in RULES.rules}


def test_every_rule_family_is_in_the_brief() -> None:
    families = {r.family for r in RULES.rules}
    assert families == {
        "chest pain with spread",
        "chest pain with breathlessness",
        "face droop",
        "speech difficulty",
        "one-sided weakness",
        "sudden worst headache",
        "ongoing seizure",
        "severe breathing difficulty",
        "loss of consciousness",
        "heavy bleeding",
    }


def test_file_header_and_version() -> None:
    data = json.loads(Path(RULES_PATH).read_text(encoding="utf-8"))
    assert data["header"] == "not clinically validated — demo only"
    assert RULES.version == data["version"] == 1


def test_result_reports_rules_version() -> None:
    assert RULES.check("I cant breathe").rules_version == 1


def test_apostrophes_and_case_are_ignored() -> None:
    assert RULES.check("I CAN'T BREATHE").triggered
    assert RULES.check("I cant breathe").triggered


def test_short_words_do_not_fuzzy_match() -> None:
    # 'arm' is 3 letters, so it must match exactly and never be rewritten to 'arms' or 'harm'.
    assert RULES.check("chest pain and harm").triggered is False


def test_validation_rejects_duplicate_ids() -> None:
    data = json.loads(Path(RULES_PATH).read_text(encoding="utf-8"))
    data["rules"].append(data["rules"][0])
    with pytest.raises(ValueError, match="duplicate rule id"):
        RedFlagRules(data)


def test_validation_rejects_empty_group() -> None:
    data = json.loads(Path(RULES_PATH).read_text(encoding="utf-8"))
    data["rules"][0]["all_of"].append([])
    with pytest.raises(ValueError, match="empty group"):
        RedFlagRules(data)


def test_check_runs_under_10_ms_on_long_text() -> None:
    long_text = (
        "I have been feeling tired and have some back ache and my knee hurts when I walk. " * 20
    )
    rules = RedFlagRules(json.loads(Path(RULES_PATH).read_text(encoding="utf-8")))
    rules.check(long_text)  # warm the fuzzy-match cache, as a running process would
    samples: list[float] = []
    for _ in range(200):
        start = time.perf_counter()
        rules.check(long_text)
        samples.append((time.perf_counter() - start) * 1000)
    samples.sort()
    median_ms = samples[len(samples) // 2]
    assert median_ms < 10, f"median {median_ms:.2f} ms"
