# Synthetic data generator (T3)

Generates a fictitious hospital's simulated HIS data: 25 practitioners on weekly rosters across the
8 routing targets, 5,000 patients, about six months of appointments with outcomes, and one "today"
queue. All people, phones and records are synthetic.

## Run

From the repository root (the generator imports `app.db` for the target rule):

```bash
make db && make seed        # local test database, then seed 42
# or directly:
PYTHONPATH=services/api uv run --project services/api python -m data.generators.seed --seed 42
PYTHONPATH=services/api uv run --project services/api python -m data.generators.seed --seed 42 --dry-run
```

- The default target is the local test database (`TEST_DATABASE_URL`). Supabase is used only with
  `MIGRATE_TARGET=supabase` in the process environment (CLAUDE.md §2, rule 10).
- Loading replaces the generated rows in `his` (appointments, slots, practitioners, patients). The
  8 routing targets in `his.departments` are migration seed data and are kept.
- The output prints a SHA-256 checksum over every generated table. The same seed and `--as-of` date
  always give the same checksum, so two runs can be compared.

## Reference figures (public sources)

These figures come from search-result summaries. The full papers were not read, so treat each as
unverified until checked. They are context for the chosen parameters and are not inputs to the
generator.

| Quantity | Figure found | Source | Status |
|---|---|---|---|
| Consultation time, India (community medicine OPDs, 2024) | mean consultation 6.5 min (SD 13.7); mean waiting time 98.6 min | [Indian Journal of Community Medicine, Apr 2024](https://doaj.org/article/eddf9f61ef654d8ea8c61cea48214dd9) | Used as context for the 10-minute slot length |
| Consultation time, government super-specialty clinics (2018 data) | about 2 min per patient in neurology, gastroenterology and oncology, which each saw over 200 patients per day; surgery about 10 min | [Patient-doctor ratio across nine super speciality clinics in government hospital (BVS record)](https://search.bvsalud.org/gim/resource/en/sea-201648) | Context only: 10-minute slots are a deliberate private-hospital choice |
| Missed outpatient appointments, tertiary hospital, India (2024) | study exists; the rate was not extracted from the abstract | [IJCMPH, article 15981](https://www.ijcmph.com/index.php/ijcmph/article/view/15981) | No usable number; the generator's rate is an assumption (below) |
| Outpatient utilisation, India | NSS 75th round (2017–18) is the source for per-capita rates; per-1,000 figures were not extracted | [Mukhopadhyay 2021, working paper](https://pure.jgu.edu.in/id/eprint/1672/1/Mukhopadhyay2021.pdf) | Not used; no figure taken |
| OPD utilisation trend, India (2004–2014) | OPD utilisation rose about 6%; outpatient care is largely private | [Brookings, Health and Morbidity](https://www.brookings.edu/wp-content/uploads/2016/12/201612_Health-and-Morbidity.pdf) | Context only |

Rejected sources:
- A promotional page citing a median private-hospital no-show rate of 32% in India. The underlying
  analysis could not be found, so it is not used.
- A Seoul tertiary hospital no-show rate of 6.12%. It is not an Indian figure, and I did not retrieve
  its source link, so it is not used.

Gap: no verified Indian no-show rate was found. The generator's rate is therefore an assumption and
is labelled as one. Replace it when a verified source is found.

## Assumptions (not sourced)

- **Volume:** 5,000 patients over about 6 months (the T3 brief). That gives roughly 50 appointments
  per working day across 25 doctors, a small demo volume.
- **Roster:** each doctor works 5 of the 6 days Monday to Saturday, with a morning session (09:00–13:00)
  and, on 40% of doctor-days, an evening session (17:00–19:00). Slots are 10 minutes.
- **Visits per patient:** 0–5 visits over the window, weighted 0.15 / 0.30 / 0.25 / 0.17 / 0.08 / 0.05.
- **Target mix:** General Medicine 35%, Orthopedics 15%, Cardiology 15%, Neurology sub-specialties 35%
  (Stroke 8%, Epilepsy 5%, Movement 4%, Headache 9%, Neuromuscular 9%).
- **Lead time:** exponential, mean 6 days, capped at 60. Walk-ins are 20% of visits and booked 30
  minutes before the slot.
- **Reminders:** sent for 70% of pre-booked appointments.
- **Cancellations:** 4% of past appointments.
- **Today's queue:** 60% of today's appointments are already "arrived".

## No-show model used to generate outcomes (assumption, not a sourced figure)

For each past, non-cancelled visit:

```
logit(p) = -2.2
         + 0.03 * lead_days (cap 60)
         + 0.5  * prior_no_shows (cap 3)
         + 0.25 * [visit is Monday or Saturday]
         + 0.2  * [band = mid] + 0.5 * [band = far]
         - 0.9  * [reminder sent]
         + N(0, 0.5)
outcome = no_show if U(0,1) < sigmoid(logit(p)) else completed
```

The formula gives the model real signal to learn. The current seed-42 run gives these past no-show
rates:

| Group | No-show rate |
|---|---|
| Reminder sent | 7.2% |
| No reminder | 16.5% |
| Near / mid / far | 9.5% / 10.5% / 15.0% |
| Overall (past) | 11.3% |

Coefficients live in `config.py`. T10 must use only the stored columns (lead time, prior no-shows,
day of week, distance band, reminder) and must not read these coefficients.

## Names and identifiers

- First names come from Faker `en_IN`. Faker's other Indian locales produce non-Latin scripts, and
  this system is English-only, so they are not used.
- Surnames come from regional pools in Latin script (Kannada, Tamil, Malayalam, Telugu, Hindi,
  Punjabi, Bengali, Gujarati, Marathi, Odia), weighted toward Bengaluru's mix. Faker has no Kannada
  or Telugu first-name locale, so those are covered by surname pools.
- Phones are `+91` followed by a mobile prefix of 6–9 and nine digits, unique per patient.
- Localities are real Bengaluru localities. Their distance band is relative to a fictitious central
  hospital; the hospital's real location is not modelled.

## Sanity checks (`validate`)

Run on every generation. Any failure stops the load.

- No slot holds more than one live (non-cancelled) appointment.
- Each appointment's `slot_start` equals its slot's start; no appointment is booked after its slot.
- Every slot ends after it starts.
- Ages are between 1 and 95.
- Female share is 40–60% and male share is 35–60%.
- Phones match the `+91` mobile format and are unique.
- All 8 routing targets have at least one practitioner.
- The past no-show rate is between 5% and 35%.

## Limitations

- Slot capacity is not tuned to demand, so most slots stay empty.
- Distance is a three-band category, not kilometres.
- Outcomes are generated, not observed. Any model result on this data shows that the model can
  recover the generator's formula, not real-world accuracy.
