# Risk register

Known risks of the OPD Intake & Routing System, what the demo does about them, and what a
production version would need. All data in the demo is synthetic.

| ID | Risk | Likelihood / impact | Demo (v1) mitigation | Production mitigation | Status |
|---|---|---|---|---|---|
| R-01 | **Unknown names reach the LLM.** A patient types the name of a person the system was not told about (a relative, a doctor, a neighbour). Redaction removes the patient's own name, phone and locality (known from check-in) and pattern-shaped data (Indian mobile numbers, email, 12-digit ID), but it cannot recognise an arbitrary name. That name would be sent to the LLM provider and stored in the trace. | Medium / Medium | Kiosk helper text above the complaint box: "Please don't type names of people" (T11). Presidio pattern recognisers plus deny-lists for the patient's own name parts, phone and locality (T7). Only age, sex and symptom text are sent; the LLM never sees the check-in record. | Add a stronger name detector (a trained name-recognition model) that **we host ourselves**, so the text is checked before it leaves our servers. Measure it on a labelled test set of complaint texts and gate releases on its recall. | Open, accepted for demo |
