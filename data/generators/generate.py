"""Deterministic synthetic HIS data: patients, practitioners, slots, appointments.

One seeded random stream drives everything, so the same seed and as-of date always produce the
same dataset and the same checksum. All data is synthetic.
"""

from __future__ import annotations

import hashlib
import json
import math
import random
import re
import uuid
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from typing import Any

from faker import Faker

from data.generators import config as cfg

PHONE_RE = re.compile(r"^\+91[6-9]\d{9}$")


@dataclass(frozen=True)
class Practitioner:
    id: uuid.UUID
    target_code: str
    name: str


@dataclass(frozen=True)
class Patient:
    id: uuid.UUID
    phone: str
    name: str
    age: int
    sex: str
    locality: str
    distance_band: str
    created_at: datetime


@dataclass(frozen=True)
class Slot:
    id: uuid.UUID
    practitioner_id: uuid.UUID
    target_code: str
    start_at: datetime
    end_at: datetime


@dataclass(frozen=True)
class Appointment:
    id: uuid.UUID
    slot_id: uuid.UUID
    patient_id: uuid.UUID
    status: str
    channel: str
    booked_at: datetime
    slot_start: datetime
    reminder_sent: bool


@dataclass(frozen=True)
class Dataset:
    seed: int
    as_of: date
    practitioners: list[Practitioner]
    patients: list[Patient]
    slots: list[Slot]
    appointments: list[Appointment]


def _uuid(rng: random.Random) -> uuid.UUID:
    return uuid.UUID(bytes=rng.randbytes(16), version=4)


def _weighted(rng: random.Random, weights: dict[str, float]) -> str:
    return rng.choices(list(weights), weights=list(weights.values()))[0]


def _sigmoid(x: float) -> float:
    return 1.0 / (1.0 + math.exp(-x))


def _surname(rng: random.Random) -> str:
    region = _weighted(rng, cfg.REGION_WEIGHTS)
    if region == "generic":
        return ""  # caller uses a Faker last name
    return rng.choice(cfg.SURNAMES[region])


def _roster(rng: random.Random) -> list[tuple[int, list[tuple[int, int]]]]:
    """Five working days Monday-Saturday, each with a morning session and maybe an evening one."""
    days = sorted(rng.sample(range(6), 5))
    roster = []
    for weekday in days:
        sessions = [cfg.MORNING]
        if rng.random() < cfg.P_EVENING_SESSION:
            sessions.append(cfg.EVENING)
        roster.append((weekday, sessions))
    return roster


def _make_practitioners(
    rng: random.Random, fake: Faker
) -> tuple[list[Practitioner], dict[uuid.UUID, list[tuple[int, list[tuple[int, int]]]]]]:
    practitioners: list[Practitioner] = []
    rosters: dict[uuid.UUID, list[tuple[int, list[tuple[int, int]]]]] = {}
    for spec in cfg.TARGETS:
        for _ in range(spec.doctors):
            surname = _surname(rng) or fake.last_name()
            pid = _uuid(rng)
            practitioners.append(
                Practitioner(id=pid, target_code=spec.code, name=f"{fake.first_name()} {surname}")
            )
            rosters[pid] = _roster(rng)
    return practitioners, rosters


def _make_slots(
    rng: random.Random,
    as_of: date,
    practitioners: list[Practitioner],
    rosters: dict[uuid.UUID, list[tuple[int, list[tuple[int, int]]]]],
) -> list[Slot]:
    first_day = as_of - timedelta(days=cfg.PAST_DAYS)
    last_day = as_of + timedelta(days=cfg.FUTURE_DAYS)
    slots: list[Slot] = []
    step = timedelta(minutes=cfg.SLOT_MINUTES)
    for prac in practitioners:
        roster = dict(rosters[prac.id])
        day = first_day
        while day <= last_day:
            for start_min, end_min in roster.get(day.weekday(), []):
                minute = start_min
                while minute < end_min:
                    start = datetime.combine(day, time(minute // 60, minute % 60), tzinfo=cfg.TZ)
                    slots.append(
                        Slot(
                            id=_uuid(rng),
                            practitioner_id=prac.id,
                            target_code=prac.target_code,
                            start_at=start,
                            end_at=start + step,
                        )
                    )
                    minute += cfg.SLOT_MINUTES
            day += timedelta(days=1)
    return slots


def _make_patients(rng: random.Random, fake: Faker, as_of: date) -> list[Patient]:
    patients: list[Patient] = []
    phones: set[str] = set()
    for _ in range(cfg.N_PATIENTS):
        sex = _weighted(rng, cfg.SEX_WEIGHTS)
        band_lo, band_hi, _ = rng.choices(cfg.AGE_BANDS, weights=[b[2] for b in cfg.AGE_BANDS])[0]
        age = rng.randint(band_lo, band_hi)
        first = fake.first_name_female() if sex == "female" else fake.first_name_male()
        region_surname = _surname(rng)
        surname = region_surname or fake.last_name()
        while True:
            phone = f"+91{rng.randint(6, 9)}{rng.randint(0, 999_999_999):09d}"
            if phone not in phones:
                phones.add(phone)
                break
        distance_band = _weighted(rng, cfg.BAND_WEIGHTS)
        locality = rng.choice(cfg.LOCALITIES[distance_band])
        days_before_window = rng.randint(cfg.PAST_DAYS + 1, 730)
        created = datetime.combine(
            as_of - timedelta(days=days_before_window), time(rng.randint(8, 19), 0), tzinfo=cfg.TZ
        )
        patients.append(
            Patient(
                id=_uuid(rng),
                phone=phone,
                name=f"{first} {surname}",
                age=age,
                sex=sex,
                locality=locality,
                distance_band=distance_band,
                created_at=created,
            )
        )
    return patients


def _no_show_probability(
    lead_days: int,
    prior_no_shows: int,
    slot_start: datetime,
    band: str,
    reminder: bool,
    rng: random.Random,
) -> float:
    dow = slot_start.weekday()
    logit = (
        cfg.NO_SHOW_INTERCEPT
        + cfg.NO_SHOW_PER_LEAD_DAY * min(lead_days, cfg.MAX_LEAD_DAYS)
        + cfg.NO_SHOW_PER_PRIOR_NO_SHOW * min(prior_no_shows, 3)
        + (cfg.NO_SHOW_MON_OR_SAT if dow in (0, 5) else 0.0)
        + (
            cfg.NO_SHOW_BAND_MID
            if band == "mid"
            else cfg.NO_SHOW_BAND_FAR
            if band == "far"
            else 0.0
        )
        + (cfg.NO_SHOW_REMINDER if reminder else 0.0)
        + rng.gauss(0.0, cfg.NOISE_SD)
    )
    return _sigmoid(logit)


@dataclass
class _Visit:
    patient_index: int
    slot: Slot
    channel: str
    booked_at: datetime
    reminder: bool


def _make_appointments(
    rng: random.Random,
    as_of: date,
    patients: list[Patient],
    slots: list[Slot],
) -> list[Appointment]:
    # Free slots per (target, day), kept in a stable order.
    free: dict[tuple[str, date], list[Slot]] = defaultdict(list)
    for slot in slots:
        free[(slot.target_code, slot.start_at.date())].append(slot)
    days_by_target: dict[str, list[date]] = defaultdict(list)
    for target, day in free:
        days_by_target[target].append(day)
    for target in days_by_target:
        days_by_target[target].sort()

    visits: list[_Visit] = []
    for p_index, patient in enumerate(patients):
        count = rng.choices(range(len(cfg.VISIT_COUNT_WEIGHTS)), weights=cfg.VISIT_COUNT_WEIGHTS)[0]
        for _ in range(count):
            target = _weighted(rng, {t.code: t.visit_weight for t in cfg.TARGETS})
            options = days_by_target[target]
            chosen: Slot | None = None
            for _attempt in range(20):
                day = options[rng.randrange(len(options))]
                candidates = free[(target, day)]
                if candidates:
                    chosen = candidates.pop(rng.randrange(len(candidates)))
                    break
            if chosen is None:
                continue
            if rng.random() < cfg.WALK_IN_SHARE:
                booked = chosen.start_at - timedelta(minutes=30)
                channel, reminder = "walk_in", False
            else:
                lead = min(int(rng.expovariate(1.0 / cfg.MEAN_LEAD_DAYS)), cfg.MAX_LEAD_DAYS)
                booked = chosen.start_at - timedelta(days=lead)
                channel, reminder = "pre_booked", rng.random() < cfg.REMINDER_SHARE
            created = patient.created_at
            booked = max(booked, created)
            visits.append(_Visit(p_index, chosen, channel, booked, reminder))

    # Outcomes, per patient in chronological order so prior no-shows are known.
    by_patient: dict[int, list[_Visit]] = defaultdict(list)
    for visit in visits:
        by_patient[visit.patient_index].append(visit)

    appointments: list[Appointment] = []
    for p_index in sorted(by_patient):
        prior_no_shows = 0
        for visit in sorted(by_patient[p_index], key=lambda v: v.slot.start_at):
            day = visit.slot.start_at.date()
            if day < as_of:
                if rng.random() < cfg.CANCEL_SHARE_PAST:
                    status = "cancelled"
                else:
                    lead = max((visit.slot.start_at.date() - visit.booked_at.date()).days, 0)
                    band = patients[p_index].distance_band
                    p_no = _no_show_probability(
                        lead, prior_no_shows, visit.slot.start_at, band, visit.reminder, rng
                    )
                    status = "no_show" if rng.random() < p_no else "completed"
                    if status == "no_show":
                        prior_no_shows += 1
            elif day == as_of:
                status = "arrived" if rng.random() < cfg.ARRIVED_SHARE_TODAY else "booked"
            else:
                status = "booked"
            appointments.append(
                Appointment(
                    id=_uuid(rng),
                    slot_id=visit.slot.id,
                    patient_id=patients[p_index].id,
                    status=status,
                    channel=visit.channel,
                    booked_at=visit.booked_at,
                    slot_start=visit.slot.start_at,
                    reminder_sent=visit.reminder,
                )
            )
    appointments.sort(key=lambda a: (a.slot_start, str(a.id)))
    return appointments


def generate(seed: int = cfg.DEFAULT_SEED, as_of: date = cfg.DEFAULT_AS_OF) -> Dataset:
    rng = random.Random(seed)
    fake = Faker("en_IN")
    fake.seed_instance(seed)
    practitioners, rosters = _make_practitioners(rng, fake)
    patients = _make_patients(rng, fake, as_of)
    slots = _make_slots(rng, as_of, practitioners, rosters)
    appointments = _make_appointments(rng, as_of, patients, slots)
    return Dataset(seed, as_of, practitioners, patients, slots, appointments)


def checksum(ds: Dataset) -> str:
    """SHA-256 over every table in a canonical form. Equal datasets give equal checksums."""
    digest = hashlib.sha256()
    tables: list[tuple[str, list[dict[str, Any]]]] = [
        ("practitioners", [vars(p) for p in ds.practitioners]),
        ("patients", [vars(p) for p in ds.patients]),
        ("slots", [vars(s) for s in ds.slots]),
        ("appointments", [vars(a) for a in ds.appointments]),
    ]
    for name, rows in tables:
        digest.update(name.encode())
        for row in rows:
            digest.update(json.dumps(row, sort_keys=True, default=str).encode())
    return digest.hexdigest()


def summary(ds: Dataset) -> dict[str, Any]:
    past = [a for a in ds.appointments if a.slot_start.date() < ds.as_of]
    statuses = Counter(a.status for a in past)
    decided = statuses["completed"] + statuses["no_show"]
    today = Counter(a.status for a in ds.appointments if a.slot_start.date() == ds.as_of)
    return {
        "seed": ds.seed,
        "as_of": ds.as_of.isoformat(),
        "practitioners": len(ds.practitioners),
        "patients": len(ds.patients),
        "slots": len(ds.slots),
        "appointments": len(ds.appointments),
        "past_statuses": dict(statuses),
        "no_show_rate_past": round(statuses["no_show"] / decided, 4) if decided else None,
        "today_queue": dict(today),
        "checksum_sha256": checksum(ds),
    }


def validate(ds: Dataset) -> list[str]:
    """Sanity checks from BUILD_PLAN T3. Returns a list of failures; empty means pass."""
    failures: list[str] = []
    live_per_slot = Counter(a.slot_id for a in ds.appointments if a.status != "cancelled")
    if any(n > 1 for n in live_per_slot.values()):
        failures.append("double-booked slot")
    slot_by_id = {s.id: s for s in ds.slots}
    if any(a.slot_start != slot_by_id[a.slot_id].start_at for a in ds.appointments):
        failures.append("appointment slot_start does not match its slot")
    if any(a.booked_at > a.slot_start for a in ds.appointments):
        failures.append("appointment booked after its slot")
    if any(s.end_at <= s.start_at for s in ds.slots):
        failures.append("slot ends before it starts")
    ages = [p.age for p in ds.patients]
    if min(ages) < 1 or max(ages) > 95:
        failures.append("age outside 1-95")
    n = len(ds.patients)
    female = sum(p.sex == "female" for p in ds.patients) / n
    male = sum(p.sex == "male" for p in ds.patients) / n
    if not (0.40 <= female <= 0.60) or not (0.35 <= male <= 0.60):
        failures.append(f"implausible sex mix (female {female:.2f}, male {male:.2f})")
    if not all(PHONE_RE.match(p.phone) for p in ds.patients):
        failures.append("phone not in +91 mobile format")
    if len({p.phone for p in ds.patients}) != n:
        failures.append("duplicate phone numbers")
    targets_with_doctors = {p.target_code for p in ds.practitioners}
    if targets_with_doctors != {t.code for t in cfg.TARGETS}:
        failures.append("not every routing target has a practitioner")
    rate = summary(ds)["no_show_rate_past"]
    if rate is None or not (0.05 <= rate <= 0.35):
        failures.append(f"no-show rate outside 5-35% (got {rate})")
    return failures
