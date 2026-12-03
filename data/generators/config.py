"""Generator settings. Each number is a modelling choice; reference figures are in README.md."""

from dataclasses import dataclass
from datetime import date
from zoneinfo import ZoneInfo

DEFAULT_SEED = 42
DEFAULT_AS_OF = date(2026, 12, 3)  # fixed "today" so the output is reproducible
N_PATIENTS = 5000
PAST_DAYS = 182  # about six months of history
FUTURE_DAYS = 14  # bookable window after "today"
SLOT_MINUTES = 10
TZ = ZoneInfo("Asia/Kolkata")

MORNING = (9 * 60, 13 * 60)
EVENING = (17 * 60, 19 * 60)
P_EVENING_SESSION = 0.4  # share of doctor-days that also run an evening session


@dataclass(frozen=True)
class TargetSpec:
    code: str  # his.departments.code of the routing target (migration 0003)
    doctors: int
    visit_weight: float


TARGETS: tuple[TargetSpec, ...] = (
    TargetSpec("GM", 5, 0.35),
    TargetSpec("ORTHO", 4, 0.15),
    TargetSpec("CARDIO", 4, 0.15),
    TargetSpec("NEURO_STROKE", 3, 0.08),
    TargetSpec("NEURO_EPILEPSY", 2, 0.05),
    TargetSpec("NEURO_MOVEMENT", 2, 0.04),
    TargetSpec("NEURO_HEADACHE", 2, 0.09),
    TargetSpec("NEURO_NEUROMUSCULAR", 3, 0.09),
)

# Age bands: (min age, max age, weight). Sanity check requires ages 1-95.
AGE_BANDS: tuple[tuple[int, int, float], ...] = (
    (1, 17, 0.12),
    (18, 39, 0.30),
    (40, 59, 0.30),
    (60, 95, 0.28),
)
SEX_WEIGHTS: dict[str, float] = {"female": 0.47, "male": 0.52, "other": 0.01}

# Visits per patient over the window: 0..5 visits.
VISIT_COUNT_WEIGHTS: tuple[float, ...] = (0.15, 0.30, 0.25, 0.17, 0.08, 0.05)

WALK_IN_SHARE = 0.20
MEAN_LEAD_DAYS = 6.0
MAX_LEAD_DAYS = 60
REMINDER_SHARE = 0.70  # share of pre-booked appointments with a reminder sent
CANCEL_SHARE_PAST = 0.04  # share of past appointments cancelled before the visit
ARRIVED_SHARE_TODAY = 0.60  # share of today's queue already checked in

# Localities relative to a fictitious central hospital. Band = distance from the hospital.
LOCALITIES: dict[str, tuple[str, ...]] = {
    "near": (
        "Indiranagar",
        "Richmond Town",
        "Shivajinagar",
        "Malleshwaram",
        "Basavanagudi",
        "Jayanagar",
    ),
    "mid": ("Koramangala", "HSR Layout", "Rajajinagar", "JP Nagar", "BTM Layout", "Hebbal"),
    "far": ("Whitefield", "Electronic City", "Yelahanka", "Bannerghatta Road", "Hoskote"),
}
BAND_WEIGHTS: dict[str, float] = {"near": 0.35, "mid": 0.40, "far": 0.25}

# Surname pools by regional origin (Latin script; the system is English-only).
SURNAMES: dict[str, tuple[str, ...]] = {
    "kannada": ("Gowda", "Rao", "Shetty", "Hegde", "Naik", "Bhat", "Murthy", "Kulkarni"),
    "tamil": ("Iyer", "Pillai", "Raman", "Subramanian", "Krishnan", "Natarajan", "Murugan"),
    "malayalam": ("Nair", "Menon", "Kurup", "Varghese", "Thomas", "Pillai"),
    "telugu": ("Naidu", "Reddy", "Chowdary", "Prasad", "Rao"),
    "north_indian": ("Sharma", "Verma", "Gupta", "Singh", "Mishra", "Yadav", "Tiwari"),
    "punjabi": ("Kaur", "Gill", "Sandhu", "Dhillon"),
    "bengali": ("Chatterjee", "Banerjee", "Mukherjee", "Ghosh", "Das"),
    "gujarati": ("Patel", "Shah", "Desai", "Mehta", "Joshi"),
    "marathi": ("Deshpande", "Patil", "Joshi", "Kulkarni"),
    "odia": ("Mohanty", "Pattnaik", "Behera"),
}
REGION_WEIGHTS: dict[str, float] = {
    "kannada": 0.25,
    "tamil": 0.15,
    "malayalam": 0.12,
    "telugu": 0.12,
    "north_indian": 0.12,
    "punjabi": 0.04,
    "bengali": 0.05,
    "gujarati": 0.05,
    "marathi": 0.05,
    "odia": 0.02,
    "generic": 0.03,  # first and last names from Faker en_IN
}

# No-show model used to generate outcomes. logit(p) = terms below + N(0, NOISE_SD).
NO_SHOW_INTERCEPT = -2.2
NO_SHOW_PER_LEAD_DAY = 0.03
NO_SHOW_PER_PRIOR_NO_SHOW = 0.5  # prior no-shows capped at 3
NO_SHOW_MON_OR_SAT = 0.25
NO_SHOW_BAND_MID = 0.2
NO_SHOW_BAND_FAR = 0.5
NO_SHOW_REMINDER = -0.9
NOISE_SD = 0.5
