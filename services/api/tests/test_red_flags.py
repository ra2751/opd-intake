"""Red-flag rules: every rule has positive and negative cases, including synonyms and typos.

Pure code, no database. Runs on every CI push.
"""

import time
from pathlib import Path

import pytest
import yaml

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
    ("RF-STROKE-01", "my face droup this morning"),  # typo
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
    # stiff neck with fever and/or headache
    ("RF-MENINGITIS-01", "stiff neck and fever since yesterday"),
    ("RF-MENINGITIS-01", "I have a headache and my neck is stiff"),
    ("RF-MENINGITIS-01", "I cant bend my neck and I have a high temperature"),
    ("RF-MENINGITIS-01", "stif neck with a fevr"),  # typos
    # v4: back pain with bladder or bowel trouble
    ("RF-CAUDA-01", "back pain and I cannot control my urine since today"),
    ("RF-CAUDA-01", "lower back pain, now numbness between my legs"),
    ("RF-CAUDA-01", "my back hurts and I cant contrl my bowels"),  # typo
    # v4: neck injury
    ("RF-NECKINJURY-01", "neck pain after a road accident"),
    ("RF-NECKINJURY-01", "I fell down the stairs and my neck hurts"),
    ("RF-NECKINJURY-01", "whiplash in my neck from a crsh"),  # typo
    # v4: open or deformed fracture
    ("RF-FRACTURE-01", "I fell and my wrist is bent out of shape"),
    ("RF-FRACTURE-01", "the bone is sticking out of my leg"),
    ("RF-FRACTURE-01", "my finger looks defromed after the fall"),  # typo
    # v4: sudden vision loss
    ("RF-VISION-01", "suddenly I cannot see from one eye"),
    ("RF-VISION-01", "double vision since this morning"),
    ("RF-VISION-01", "lost my sight in one eye just now"),
    # v4: rapidly spreading weakness
    ("RF-WEAKNESS-01", "both legs became weak suddenly"),
    ("RF-WEAKNESS-01", "weakness in my legs is spreading quickly"),
    ("RF-WEAKNESS-01", "my legs are weak since yesterday, I cannot walk"),
    # v4 urgent: hot joint with fever
    ("RF-HOTJOINT-01", "my knee is hot and swollen and I have a fever"),
    ("RF-HOTJOINT-01", "red painful ankle with high temperature"),
    ("RF-HOTJOINT-01", "my big toe joint is red and I feel feverish"),
    # v4 urgent: swollen painful calf
    ("RF-CALFCLOT-01", "my left calf is swollen and painful"),
    ("RF-CALFCLOT-01", "swelling in my calf, it is warm and tender"),
    ("RF-CALFCLOT-01", "lower leg swollen and red"),
]

# Per-rule negatives: near-misses that must not fire that rule.
NEGATIVES_BY_RULE: dict[str, list[str]] = {
    "RF-CARDIAC-01": [
        "chest pain after eating spicy food",  # chest pain, no spread
        "my left arm is sore from the gym",  # arm, no chest pain
    ],
    "RF-CARDIAC-02": [
        "chest pain after eating spicy food",  # chest pain, no breathlessness
        "I am breathless after climbing the stairs",  # breathlessness, no chest pain
    ],
    "RF-STROKE-01": [
        "my face is itchy since morning",  # face, no droop
        "I have a smile on my face today",  # smile and face, no droop
    ],
    "RF-STROKE-02": [
        "I have trouble sleeping",  # trouble, not speech
        "I cant wait for the results",  # cant, not speech
    ],
    "RF-STROKE-03": [
        "my left knee hurts when I walk",  # one side, no weakness
        "my right arm hurts after lifting boxes",  # one side, no weakness
    ],
    "RF-HEADACHE-01": [
        "headache since morning, mild",  # headache, not sudden or severe
        "severe back pain since monday",  # severe, not headache
    ],
    "RF-SEIZURE-01": [
        "I had a fit of laughter yesterday",  # fit, no ongoing marker
        "my child had a seizure last year and is fine",  # seizure, no ongoing marker
    ],
    "RF-BREATH-01": [
        "my breathing is normal now",  # breathing, no severe phrase
        "I have a runny nose and a cough",  # respiratory symptoms, no severe phrase
    ],
    "RF-CONSCIOUS-01": [
        "I feel dizzy when I stand up",  # dizzy, not loss of consciousness
        "I feel sleepy after lunch",  # sleepy, not loss of consciousness
    ],
    "RF-BLEED-01": [
        "bleeding gums while brushing",  # bleeding, not heavy
        "a small cut on my finger, cleaned it",  # cut, no heavy bleeding
    ],
    "RF-MENINGITIS-01": [
        "stiff neck after sleeping badly",  # stiff neck alone
        "my neck is stiff from the computer",  # stiff neck alone
        "fever and headache since yesterday",  # fever and headache, no stiff neck
    ],
    "RF-CAUDA-01": [
        "back pain for a week after lifting",  # back pain alone
        "burning when I pass urine since two days",  # urine trouble, no back pain
    ],
    "RF-NECKINJURY-01": [
        "neck pain from working at the computer",  # no fall or accident
        "my neck feels stiff and I feel tired",  # 'feel' is not 'fell'
        "I had a fall and my knee hurts",  # a fall, not the neck
    ],
    "RF-FRACTURE-01": [
        "I twisted my ankle and it is swollen",  # injury, no deformity
        "I am out of shape and get tired walking",  # unfit, not a bent bone
    ],
    "RF-VISION-01": [
        "blurred vision when reading for a few months",  # slow, not sudden loss
        "I cannot see well at night for years",  # cant see, nothing sudden
    ],
    "RF-WEAKNESS-01": [
        "my legs feel weak over the last few months",  # slow; 'last' is not 'fast'
        "my left leg is weak since last week",  # one leg, nothing sudden or spreading
    ],
    "RF-HOTJOINT-01": [
        "my knee is swollen and painful when I climb stairs",  # no heat, no fever
        "fever and body pain since two days",  # fever, no hot joint
    ],
    "RF-CALFCLOT-01": [
        "cramps in my calf at night",  # calf, not swollen
        "half my leg feels swollen and painful",  # 'half' is not 'calf'
    ],
}

# Texts that must not fire any rule. Includes near-misses of each family.
NEGATIVES: list[str] = [
    "mild cold and fever for two days",
    # Found by the T6 golden-set false-alarm check: everyday words one edit from rule words.
    "Hip pain and I am finding it hard to walk.",  # finding, not fainting
    "Trouble finding words when I talk since yesterday.",  # finding, not fainting
    "Headaches a few times a week, the light makes it worse.",  # worse, not worst
    "Pain on the right side of my head, I have taken painkillers every day this week.",
    "Throbbing headache every few days, I feel sick and I vomit.",  # every, not ever
    "My arms are getting weaker each month and I drop things.",  # month, not mouth
    "Headache on the right side for a week.",  # week, not weak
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


@pytest.mark.parametrize(
    ("rule_id", "text"),
    [(rule_id, text) for rule_id, texts in NEGATIVES_BY_RULE.items() for text in texts],
)
def test_per_rule_negative_does_not_fire_that_rule(rule_id: str, text: str) -> None:
    fired = [h.rule_id for h in RULES.check(text).hits]
    assert rule_id not in fired, (text, fired)


def test_every_rule_has_positive_and_negative_cases() -> None:
    rule_ids = {r.id for r in RULES.rules}
    positives = {rule_id for rule_id, _ in POSITIVES}
    assert positives == rule_ids
    assert set(NEGATIVES_BY_RULE) == rule_ids
    for rule_id in rule_ids:
        assert sum(1 for r, _ in POSITIVES if r == rule_id) >= 2, rule_id
        assert len(NEGATIVES_BY_RULE[rule_id]) >= 2, rule_id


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
        "stiff neck with fever or headache",
        "back pain with bladder or bowel trouble",
        "neck injury",
        "open or deformed fracture",
        "sudden vision loss",
        "rapidly spreading weakness",
        "hot joint with fever",
        "swollen painful calf",
    }


def test_only_hot_joint_and_calf_clot_are_urgent() -> None:
    """Urgent = a staff priority tag, no emergency screen. Every other rule is an emergency."""
    urgent = {r.id for r in RULES.rules if r.level == "urgent"}
    assert urgent == {"RF-HOTJOINT-01", "RF-CALFCLOT-01"}
    assert all(r.level == "emergency" for r in RULES.rules if r.id not in urgent)
    assert RULES.is_urgent("RF-CALFCLOT-01") and not RULES.is_urgent("RF-CAUDA-01")


def test_file_header_and_version() -> None:
    data = yaml.safe_load(Path(RULES_PATH).read_text(encoding="utf-8"))
    assert data["header"] == "not clinically validated — demo only"
    assert RULES.version == data["version"] == 4


def test_result_reports_rules_version() -> None:
    assert RULES.check("I cant breathe").rules_version == 4


def test_apostrophes_and_case_are_ignored() -> None:
    assert RULES.check("I CAN'T BREATHE").triggered
    assert RULES.check("I cant breathe").triggered


def test_short_words_do_not_fuzzy_match() -> None:
    # 'arm' is 3 letters, so it must match exactly and never be rewritten to 'arms' or 'harm'.
    assert RULES.check("chest pain and harm").triggered is False


def _load_raw() -> dict[str, object]:
    data = yaml.safe_load(Path(RULES_PATH).read_text(encoding="utf-8"))
    assert isinstance(data, dict)
    return data


def test_validation_rejects_duplicate_ids() -> None:
    data = _load_raw()
    rules = data["rules"]
    assert isinstance(rules, list)
    rules.append(rules[0])
    with pytest.raises(ValueError, match="duplicate rule id"):
        RedFlagRules(data)


def test_validation_rejects_empty_group() -> None:
    data = _load_raw()
    rules = data["rules"]
    assert isinstance(rules, list)
    first = rules[0]
    assert isinstance(first, dict)
    first["all_of"].append([])
    with pytest.raises(ValueError, match="empty group"):
        RedFlagRules(data)


def test_check_runs_under_10_ms_on_long_text() -> None:
    long_text = (
        "I have been feeling tired and have some back ache and my knee hurts when I walk. " * 20
    )
    rules = RedFlagRules(_load_raw())
    rules.check(long_text)  # warm the match cache, as a running process would
    samples: list[float] = []
    for _ in range(200):
        start = time.perf_counter()
        rules.check(long_text)
        samples.append((time.perf_counter() - start) * 1000)
    samples.sort()
    median_ms = samples[len(samples) // 2]
    assert median_ms < 10, f"median {median_ms:.2f} ms"
