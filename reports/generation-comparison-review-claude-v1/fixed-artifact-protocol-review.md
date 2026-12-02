# Review of `fixed-artifact-comparison-v1/protocol.md` (remaining issues only)

Date: 2026-11-19. Author: Claude, from an independent agent's read-only
review. Findings are against protocol sha `ffd77f7b…`, planner sha
`890ab3cb…` and classifier sha `37c8b8c6…`; the planner changed twice during
the review. Nothing was run against a provider.

**B1 to B6 from the earlier review are resolved in the protocol text.** The
classifier agrees with a first-match reading of the decision table on all
4,802 count combinations. Not ready to freeze: three blocking gaps remain.

## Blocking

**BL1. The prose-unavailable branch is discretionary and its outcome is
already fixed.** "Other available arms may run; overall comparative
attribution remains incomplete." "May" leaves the choice until after the
prose draw is seen. If the arms run, the classifier returns `incomplete` for
both decoders even with atoms 6 of 6: 36 calls, about $17 reserved, for a
label known in advance.
*Fix:* choose now: stop before generation, or run with a predeclared
three-arm table.

**BL2. The planner cannot represent "prose failed mechanical parsing".**
`_load_prose` (`scripts/run_fixed_artifact_campaign.py:84-87`) returns
"unavailable" only when the file is absent; an invalid prose file raises and
aborts the plan, against "retain the raw response and mark the prose arm
unavailable". "Mechanical parsing" is undefined: JSON only, or the full
validator?
*Fix:* define it as the validator at its hash; catch the failure and record
status, raw-response hash and error.

**BL3. The prose reviewer instrument is inherited by name and may not fit
prose.** "Use the same record-isolated source-only review instructions" gives
no hash, and the planner does not bind the instruction file. The campaign-2
reviewer instructions never mention distillations or a summary field. A
multi-sentence summary falls under the compound-field rule (a field fails if
one sub-claim fails), so one prose field fails on any bad sub-claim while
atoms are judged per short field. No reviewer model is named.
*Fix:* bind the instruction and packet-builder hashes, name the reviewer,
state the unit of judgement for prose.

## Should fix

- **S1. The fidelity table is a stub.** The planner writes only status and
  hashes. Missing: per-field columns, the separate `unknowns` report,
  denominators (atoms have about five field types, prose two), the rule for a
  field with one valid review (atom record 10), and a label marking the
  adjudication as a model's reading. "Independent adjudication if available"
  allows one to be added after results.
- **S2. The incomplete row is broader than campaign 2's.** Atoms 6 of 6 with
  one low-precision task-only pick returns `incomplete`. A low-precision,
  failed or no-eligible pick is non-positive, so it cannot change the bounds;
  with 31 picks per decoder, "incomplete" becomes the likeliest label.
  Restrict it to unattempted calls or disclose the tightening.
- **S3. Two cross-decoder fall-throughs** (`generation/fixed_artifact_decisions.py:117`).
  A lead under one decoder with `incomplete` under the other returns
  "decoder-dependent", which is missing data, not disagreement. Identical
  labels with different content return "same label": one decoder against
  atoms via raw, the other via prose.
- **S4. "Mixed source result" covers cells with no mixture** (task-only 1 and
  all sources 0). Rename, and state that the first matching row applies.
- **S5. Shared control rows break the classifier:** untagged control rows
  raise or form a third group. State that control rows are duplicated per
  decoder, and test it.
- **S6. Controls can void the whole spend and are free to check first.** Any
  positive random or control pick blocks attribution for both decoders.
  Nothing orders those free runs before the 48 paid calls.
- **S7. Fees are not in the reservation.** Planner total $23.62 (prose draw
  $0.35, Opus $7.75, stronger decoder $15.52): $0.88 under the campaign cap
  and $1.24 under the phase cap. The reservation function has no fee term
  although the protocol says "applicable fees"; a fee of 3.7% or more fails
  the cap. The stronger decoder's prices appear only in the planner file with
  no source. The protocol's "$23.57" is stale.
- **S8. Inherited by name only:** the picker, comparator amendment, control
  selection, reviewer instructions, preparation validator and any dataset or
  partition hash are not in the planner's bound hashes.

## Disclose

- One truncated response ends the campaign as incomplete for both decoders.
  The schedule is balanced (every eight calls cover each decoder and arm
  once); partial counts should be stated as descriptive only.
- "Low reasoning effort, omitted temperature, 12,288 output tokens for both"
  is asserted, not checked for the stronger decoder; if reasoning counts
  inside the cap, truncation risk differs by decoder.
- No leakage found. No overclaim found; add "under this decoder" to the
  against-atoms label.
