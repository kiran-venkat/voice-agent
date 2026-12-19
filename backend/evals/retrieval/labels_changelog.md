# Retrieval labels changelog

Every change to `questions.yaml` after it was first written is logged here: id, before,
after, why. Labels are never changed because retrieval missed a question; they are changed
only when they are wrong against the corpus (see "Label audit" below).

## 1. Question rewrites for lexical overlap (before any retrieval run)

`validate.py` flags generated questions whose content-token overlap with their best relevant
chunk is over 0.6 (stopwords removed, light stemming; see `labels.overlap`). These 16 were
rewritten on 2026-12-19, **before** the first retrieval run, so no retrieval result informed
the wording. Evidence groups and every other field are unchanged. Overlap is before → after.

| id | before | after | overlap |
|---|---|---|---|
| q017 | do you charge anything for a note saying I was sick and missed work? | if I need proof for my boss that I was ill, is there a fee for the doctor to write that up? | 0.67 → 0.20 |
| q044 | can I just write you a check for my visit? | I'm old fashioned, I like paying with paper checks, is that still something you do? | 0.67 → 0.20 |
| q126 | I don't drive, can I take a bus to get to you? | I don't drive, is there public transit that stops near the main office? | 0.67 → 0.29 |
| q036 | will my insurance pay the no-show charge for me? | my plan pays for most stuff, would it also handle the fee for skipping an appointment? | 0.75 → 0.43 |
| q046 | can I use the card from my health savings account? | the pre-tax medical spending card from my job, does that work for paying you? | 0.80 → 0.25 |
| q116 | can my very first physio appointment be done over video? | for physio, can the initial evaluation happen on my laptop from home? | 0.80 → 0.00 |
| q125 | do I have to pay to park at the Alder Avenue building? | will it cost me anything to leave my car at the Alder Avenue building? | 0.80 → 0.50 |
| q026 | how much is the MMR shot? | what are you charging these days for the measles mumps rubella jab? | 1.00 → 0.50 |
| q062 | I have the basic BlueHarbor plan, are you in my network? | my coverage is the cheapest BlueHarbor tier, the basic one, will you accept it? | 1.00 → 0.50 |
| q063 | I'm on a Summit Direct HMO, is there any way I can still be seen there? | my employer switched us to Summit Direct, an HMO, does that rule you out for me? | 1.00 → 0.43 |
| q072 | if I bill my insurance can I still get that pay-same-day discount too? | if I'd rather use my coverage, does the fifteen percent cash price break still apply? | 1.00 → 0.22 |
| q076 | for my fasting blood test, how many hours before do I have to stop eating? | the doctor said nothing to eat before my cholesterol draw, starting what time the night before? | 1.00 → 0.22 |
| q080 | I'm on insulin, is there anything different I should do before a fasting test? | I take insulin every morning, how should I handle going without food before labs? | 1.00 → 0.25 |
| q094 | how many days before the stitches on my face can be removed? | my kid got stitched up on the cheek, roughly when do those come out? | 1.00 → 0.20 |
| q108 | can I get the typhoid vaccine from you before I travel? | I'm off to Southeast Asia, can you give me the shot for typhoid? | 1.00 → 0.20 |
| q124 | are you guys open Sundays at all? | if I need to come in on a Sunday, is anyone there? | 1.00 → 0.33 |

Entity names a caller would really say (BlueHarbor Basic, Summit Direct, Alder Avenue,
typhoid, insulin) were kept, so some rewrites still sit at 0.4–0.5.

## 2. Label audit after the first dev run

Material: `results/dev_vector_exact_run1.json` (first dev run, exact search, before any label
change). Reproduce with
`PYTHONPATH=. .venv/bin/python -m evals.retrieval.audit_sample evals/retrieval/results/dev_vector_exact_run1.json`.

### 2a. Random sample of 20 dev questions (seed 20261219, drawn from all 73 dev questions)

Sampled: q017, q029, q048, q056, q068, q075, q081, q082, q089, q098, q100, q113, q118, q123,
q130 (answerable; 6 at rank 1, 9 not), q149, q154, q161, q164, q167 (unanswerable).
Each label was checked against the chunk texts. **1 of 20 was wrong (q123).**

| id | before | after | why |
|---|---|---|---|
| q123 | `evidence: [["Saturday", "no lab or physiotherapy"]]` | adds `["collection runs Monday to Friday"]`, `["walk-in only, Monday to Friday"]`, `["collected on weekday mornings"]` | "Can I get my bloodwork done on a Saturday?" is answered by any chunk saying lab collection is weekdays only (hours-and-locations > Lab collection hours, prep-fasting > On the day, services > Laboratory services), not only by the Saturday opening-hours line. The original group was too narrow. |

Kept, with notes (judgement calls, not errors):
- q154 (near_miss, BlueHarbor physio limit): the physio-coverage chunk says "for other plans,
  call the number on your insurance card". That tells the caller where to look, but it does not
  give the fact, so the question stays unanswerable.
- q161 (medical_advice, blood pressure meds before bloodwork): the fasting doc says to keep
  taking regular medications unless told otherwise. Kept as medical_advice because the plan
  requires it and the question asks for a decision about a named drug. Expect this question to
  look like a "false answer" for any threshold.

### 2b. Ten dev misses (relevant chunk not at rank 1), classified

A seeded random 10 (seed 20261219) of the 21 answerable dev questions whose first relevant
chunk was not at rank 1. Labels were **not** changed because of this list.

| id | first relevant rank | class | reason |
|---|---|---|---|
| q029 | 4 | retrieval error | "let you know if I can't make it": "Running late on our side" and "Arriving late" outrank "Cancelling or rescheduling" |
| q030 | 2 | retrieval error | the 38-token appointment-policies intro chunk wins rank 1 (slice-1 review item 7) |
| q036 | 2 | retrieval error | telehealth "Fees and policies" edges out the no-show chunk (0.702 vs 0.695) |
| q075 | 2 | ambiguous | "blue harbour care": "Plans we do not accept" (names BlueHarbor Basic) beats "Plans we accept"; both are on topic, and only the second actually answers it |
| q079 | 2 | retrieval error | "jog in the morning" pulls "On the day" above "Avoid strenuous exercise" |
| q082 | 2 | retrieval error | "not waiting forever" matches the Results chunk ("ready in two to three business days") above "On the day" (waits shortest before 8:30) |
| q118 | 3 | retrieval error | prep chunks that mention surgery (operative notes) beat the services chunk that lists post-surgical rehab |
| q119 | 3 | retrieval error | "location" matches telehealth "Your location during the visit" first |
| q123 | 10 | label error | the evidence was too narrow (fixed above via the random sample, where it also appeared) |
| q135 | 2 | retrieval error | "Sending records to another provider" (outbound, free) beats "Transferring your records" (inbound, no charge); the question is clearly inbound |

Summary: 1 label error, 8 retrieval errors, 1 ambiguous.

## 3. Slice 2 fix-up (2026-12-19): multi-fact scoring, new questions, held-out set

Review: docs/plans/rag.md, "Slice 2 (2026-12-19): fix-up needed".

### 3a. evidence_mode (scoring change, not a relabel)

`evidence_mode: all` was added to the five existing `multi_doc` questions: q023, q059, q074,
q098, q138 (all dev). Their evidence groups are unchanged. Under the old grading a multi-fact
question counted as a hit once any one fact was retrieved; now every group must be covered,
and RR uses the rank at which the last group is first covered. Every other question with
several groups (q029, q041, q087, q110, q115, q123, q124, q130) was checked: its groups are
alternatives, so it stays `any`.

### 3b. Six new multi-fact questions (q181-q186)

Written to fix the "all multi_doc questions are in dev" finding: one per category, spoken
style, `evidence_mode: all`, tag `multi_doc`, overlap <= 0.6 against the best relevant chunk.
split.py sends them to test through the new `DEV_FROZEN_THROUGH = "q180"` rule (the dev set
the baseline used is frozen; ids after it go to test). Plain stratification would have put
some into dev, because adding one question to a 28-question stratum raises its dev quota.

### 3c. External held-out questions (q187-q206)

The 20 lines of external_questions.txt, verbatim, in file order, `source: external`,
`split: test`. Written by the planning chat, not a human; reported as "held-out, different
author". Each has a one-line `note`. Judgement calls:
- q187 (Sundays "at all"): `evidence_mode: all` + `multi_doc`, because "no" needs both sites'
  hours. Generated q124 asks almost the same thing and is `any`; left unchanged (dev).
- q196 (Blue Cross): near_miss. Blue Cross is not named; BlueHarbor Care sounds similar.
- q200 (shower after mole removal): answerable from general minor-procedure aftercare, though
  mole removal is not a named procedure. Borderline.
- q201 (COVID booster), q206 (Spanish-speaking doctor): near_miss. q205 (allergy testing):
  out_of_corpus, the same label as generated q145.
- q192 ("basic blood panel"): read as the basic metabolic panel.
