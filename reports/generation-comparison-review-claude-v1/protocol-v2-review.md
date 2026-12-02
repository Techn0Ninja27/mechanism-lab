# Review of `generation-comparison-v2/protocol.md`

Date: 2026-11-18. Author: Claude, from an independent agent's read-only
review, with the two main claims re-checked by me against the code (linear
gains include 0; the frozen random programs mostly ignore `last_sync`).
Protocol reviewed at sha256 `5e14a3f8…` (22:58). Code was changing during the
review; line numbers are as of about 23:05. No training, network or paid
calls were made.

**Verdict: not ready for a paid call.** Four blocking findings, all free to
fix. No path from final seeds back to selection was found in the protocol or
the code.

## Blocking

**B1. The linear control cannot detect an easy win.**
"gains 0, 0.25, 0.5 and 1" (`scripts/generate_causal_campaign.py:102-123`).
Gain 0 is hold, so the group's pick is at least hold on development seeds by
construction. The other three are positive extrapolation, the direction that
lost 27 to 37 points in this regime. In the first cycle after warmup the
language gives `previous_sync` = epoch 19 and `observed_interval` = 1, so a
gain extrapolates a one-epoch slope up to 15 epochs, uncapped, which is
harsher than the earlier lag1. Expected outcome: the group picks gain 0, the
difference is exactly zero, and "linear controls did not improve" is true by
construction.
*Fix:* drop gain 0 (hold is already a separate arm). Use the four slots on
the untested side and freeze them now, for example gains −0.5 and −0.25
(damping toward the previous sync), a mean or moving average of sync values
via `memory`, and one small positive gain with the horizon capped at one
interval. Or rename it an extrapolation sanity arm and take it out of the
decision rule.

**B2. The frozen random arm is degenerate.**
Seed 20261119, `generate_causal_campaign.py:76-100`. Of the 12 frozen
programs, ten have a `predict` that ignores every observed state (`age`,
`observed_interval`, constants, `memory` fed by `age`). One reads only a
per-row scalar of `last_sync`; one reads only `previous_sync`. None is
hold-like. The arm samples "no remote information", so "no positive random
groups" is close to vacuous and cannot show whether the language has easy
wins.
*Fix:* before freezing, require the root of `predict` to be vector-typed and
to contain `last_sync`, or sample perturbations of hold. Add one program that
is numerically different but semantically hold, to calibrate what a different
trajectory alone does to the paired difference.

**B3. The decision rule can credit a representation when task-only does as
well.** "At least two of three positive calls in a model condition and no
positive random groups can motivate a separately designed replication."
Nothing conditions on task-only. Identical programs from different calls are
scored on the same seeds and the same hold runs, so "2 of 3" can be one
program counted twice; there is no canonicalisation or duplicate count.
*Fix:* add two rows. If task-only also has two or more positive calls, the
lead belongs to the task and language, not to a representation. Count
positives over distinct programs per condition, and report how many picks
reduce to hold or to a control member.

**B4. Precision is checked only after the money is spent.**
"If projected SE exceeds 0.5 percentage points, label that pick low
precision; do not add seeds or alter the threshold" and "If nobody beats
hold, close this task". The only reference on this metric is 2.71 ± 1.19 at
8 seeds: SD about 3.4, so SE about 0.60 at 32 seeds, already above 0.5. By
default every pick is "low precision". At that SD a positive label needs an
observed gain above 1.2 points; power is roughly 37% for a true 1.0-point
gain and 69% for 1.5. The label has no stated consequence, so "closed" versus
"inconclusive" can be chosen afterwards.
*Fix:* restore the free stage 0. After prompts and controls are frozen and
before any paid call, run hold, the controls and the semantically-hold
program on seeds 100–115, then fix the final seed count so projected SE is at
most 0.5. State that a low-precision pick cannot contribute to closing the
task.

## Should fix

- **S1. G1 is missing** from the protocol and the runner. Without it on the
  same final seeds, a null cannot be told from "no gap on these seeds".
- **S2. Staged execution and stop rules are absent.** `generate()` loops over
  all 12 calls; the agreed stops (fewer than two valid programs, cost over
  twice the reservation) are gone.
- **S3. A truncated response strands the campaign.** It is treated as a
  provider failure, no inventory is written, and a rerun fails on the
  existing freeze file, so paid responses cannot be evaluated without
  changing code afterwards. Record it as four invalid candidates and continue.
- **S4. "Campaign attempt" reopens retries.** The $6 check is per campaign
  directory. Say: $6 across all attempts, at most one attempt.
- **S5. The fidelity review is an unspecified gate** on a single preparation
  draw. Gate only on mechanical checks; fidelity notes are recorded and never
  gate.
- **S6. Reference bodies still differ in format.** Raw is now plain text;
  atoms and distillations are minified JSON with escaped LaTeX, and atoms
  alone carry `"executable_compatibility_proven": false` twelve times. Render
  all three in one plain style and strip validator-added fields.
- **S7. Outcome vocabulary is incomplete.** Only "positive" is defined.
- **S8. The analysis pipeline does not exist end to end.** `final_report` is
  called by no script; the runner's hold row shape does not match what it
  expects; there is no code for projected SE, the low-precision label, G1 or
  duplicate detection. Glue written after development results is a forking
  path.
- **S9. Freeze binding has gaps.** The protocol is not hashed into the plan;
  the development stage does not check code against the plan's dependency
  hashes.
- **S10. Hold is checked against a live rerun,** not against stored runs.
  Also compare with a stored seed from the confirmation study.

## Disclose

Single preparation draw per representation. Two of the five sources
(FreshGNN, Sift) advocate stable historical embeddings, close to hold, so the
packet is not uniformly pro-extrapolation. Seeds vary initialisation only;
partition and evaluation split are fixed. Hold is only about 0.8 points above
"no remote information" at the endpoint metric, so constant programs may land
within band. Sixteen picks share the same hold runs, so a single positive is
fairly likely under the null. A hypothesis over 1,200 characters or a wrong
candidate count invalidates programs, so report failure reasons by arm.

## Commitments

| | Status |
|---|---|
| a. Development-only selection, one frozen pick | Honoured in substance; "no model review filters candidates" is not stated |
| b. Failures recorded, bounds at 0 and 1 | Fully honoured |
| c. No between-condition claims, outcomes prewritten | Partial (B3, S7) |
| d. Task-blind matched preparation, identical task block | Partial (S6; leak scan has no stated criteria) |
| e. Hold expressible and exact, no exact access | Partial (S10) |
| f. Baselines not weakened | Weakened (B1, S1) |
| g. Seeds 100–115 and 200–231 unused, 12–15 untouched | Partial (not stated as unused; I found no prior use) |
| h. $6 cap, staged stops | Partial (S2, S4) |
