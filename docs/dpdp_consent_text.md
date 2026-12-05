# Kiosk consent notice

**DRAFT FOR LEGAL REVIEW. Not legal advice. Not yet shown on the kiosk.**

This is a fuller version of the consent screen the kiosk shows today. It keeps the same meaning.
Words in [square brackets] are not decided yet and must be filled in before use. English only:
there is no Hindi version, and no translation has been reviewed.

## What the kiosk shows today

The consent screen (`apps/web/src/i18n/locales/en.ts`, `consent`) says:

> **Before we start**
>
> We will ask you a few short questions about why you came today.
>
> Your answers help our staff send you to the right doctor. A computer program helps choose the
> questions. A staff member always checks the result.
>
> Only your age, sex and answers are used. Your name and phone number are not given to the
> computer program.
>
> This is not a medical diagnosis. You can ask staff for help at any time.
>
> [I agree] [I don't agree]

If the patient taps "I don't agree", the kiosk says: "That is fine. Please go to the front desk.
Our staff will help you check in."

## Draft notice

### Before we start

[Hospital name] would like to ask you a few short questions about why you came today.

**Why we ask**
We use your answers only to send you to the right clinic and to book your appointment. We do not
use them for anything else.

**What we collect**
- Your age and sex.
- The reason you came, in your own words, and your answers to our questions.
- The clinic and time we book for you.

You gave your mobile number (and, if you are new, your name and area) when you checked in. We use
these to find or create your hospital record.

**Who sees it**
- Our front-desk staff, who check where you are sent.
- The doctor you see.
- A computer program (an AI service run by another company) that helps choose the questions. It
  gets only your age, sex and answers. We remove your name, phone number and area before anything
  is sent. Please do not type the names of people.

A staff member always checks where you are sent. This is not a medical diagnosis. You can ask
staff for help at any time.

**If you say no**
Nothing changes about your care. Please go to the front desk and our staff will help you check in.
We do not keep any of your answers, because we do not ask any questions. We only count that
someone said no, without your name. The details you gave at check-in stay in your hospital record.

**Changing your mind**
You can stop at any time by asking a staff member. To withdraw your consent later, contact
[grievance contact]. [How withdrawal works and what is deleted: to be decided.]

**How long we keep it**
We keep your answers for [retention period], then delete them.

**Questions or complaints**
Contact [grievance contact].

[I agree] [I don't agree]

## Notes for the legal reviewer

These describe how the system works today, from the code:

- **Order of screens.** Check-in (mobile number; for new patients also name, age, sex, locality)
  happens before the consent screen. A new patient's record is created in the hospital system
  before consent is asked. Declining consent does not remove it. Decide whether this is
  acceptable or whether consent must come first.
- **On decline** the intake session is unlinked from the patient, no questions are asked, no AI
  call is made, and only an anonymous count (an id and a time) is stored.
- **Sent to the AI provider:** age, sex, body area tapped, complaint text and answers, after
  removing Indian mobile numbers, emails, 12-digit ID numbers and the patient's own name, phone
  and locality. A name the system was not told about (for example a relative's) may not be
  removed. The same redacted text is stored in the tracing service (Langfuse).
- **Retention:** no period is set and no deletion job exists.
- **Withdrawal:** no withdrawal process or screen exists.
- **Grievance contact:** none is named.
- **Language:** English only. Hindi is shown as "coming soon" and does not exist yet.

Regulatory context (DPDP Rules 2025 dates, CDSCO software guidance) is summarised in
`docs/system_card.md`, section 7, and also needs legal review.
