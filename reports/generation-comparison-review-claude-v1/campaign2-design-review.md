# Review of the campaign-2 design draft

Date: 2026-11-19. Author: Claude, from an independent agent's read-only
design review of `reports/generation-comparison-campaign2/protocol.md`
(sha256 `4500c9b5…`), the chunk-support calibration, and the two campaign-2
scripts as they stood during the review. The code was still being edited; I
re-checked three claims afterwards and note where the code had already moved.
No experiments, model calls or edits.

**Verdict: not ready for a paid call. Six blocking items, all free to fix.**

## Blocking

**B1. The gate depends on which reviewer is drawn.** "A fresh source-only
native reviewer … reviews all 24 records", "Any non-supported record stops
this attempt", "A second reviewer may audit the gate, but may not reverse a
failed gate". In calibration reviewer A passed a record that reviewer B and
the root check agree is unsupported. An A-like reviewer passes; a B-like
reviewer ends the single attempt. What happens if an audit finds a miss after
a pass is undefined.
*Fix:* two independent reviewers with the same frozen instruction, neither
having seen the calibration or the campaign-1 review. Record verdict is the
worse of the two. A numeric rule written before preparation, for example:
stop on any contradicted record, or on more than 2 of 12 non-supported in
either representation; otherwise proceed with flagged records reported and
unrepaired.

**B2. The criterion is not operational and the reviewer instruction is not
frozen.** "Every substantive statement, summary, input, output and condition
must be entailed by those chunks." "Substantive", "entailed" and
"contradicted" are undefined; how an input label is entailed is undefined;
whether an unknown is checked against the cited chunk or the whole source is
undefined. The two calibration reviewers produced different output shapes,
and reviewer A's entry for the missed record never lists the conditions field.
*Fix:* one written instruction, hash-bound as a dependency: one verdict per
field item with the supporting chunk sentence quoted; record verdict is the
worst item; "contradicted" means the chunk states the opposite; "unsupported"
means not stated and not following without outside knowledge; an unknown
fails if the cited chunk does state the thing.

**B3. Calibration shows nothing about sensitivity.** The 24 records had no
known negatives, so 24 of 24 is a ceiling. The one real negative was missed
by A. The criterion was designed on the same records, and the campaign-1
review had already named the disputed condition.
*Fix:* before preparation, run the frozen instruction once, offline, on the
24 old records plus a small fixed set of planted negatives (a fact from an
uncited chunk, an invented number, a reversed claim, a false unknown), with a
pre-declared pass mark for a reviewer to be used.

**B4. The preparation prompt must state everything the validator enforces.**
At review time the new prompt no longer named the top-level key and said "1–4
unique exact quotes" while the validator rejects two quotes from one chunk;
four of five sources have a single chunk, so a model giving two quotes would
end the campaign on a schema failure. On re-check the evidence-object
sentence is back in the script; the unique-chunk rule and top-level key
still need confirming.
*Fix:* restore the campaign-1 schema sentences in both prompts and add an
offline test that the prompt text contains each validator constraint.

**B5. Decision thresholds were inherited from three calls.** "A source
condition needs at least two distinct positive picks to motivate a separate
replication." Two of six is a much weaker bar than two of three. Under no
true effect, with a per-pick false-positive rate of roughly 0.4% to 2.7%, the
chance of at least one positive among 24 model picks is roughly 9% to 48%,
and all picks share the same control runs and seeds, so the true rate is
higher. Exactly one positive, source 2 versus task-only 1, and a call with no
eligible candidate are all undefined.
*Fix:* restate as a table for six calls. For example: a lead needs at least 3
distinct positives of 6 in a source condition, at most 1 in task-only, none
in random or control; 1 or 2 positives anywhere is "isolated, no lead, no
closure"; a call with no eligible pick counts in the denominator and blocks
closure. State the family-wise chance of at least one positive.

**B6. One-attempt and cap rules are not enforced by the code.** The $12 cap
is per output directory and `plan()` only needs a fresh one; smoke
directories already exist. `generate()` catches every exception and continues
(`scripts/generate_causal_campaign2.py:133,194` on re-check), against "A
provider failure stops further spending". Nothing writes the gate file from
reviewer output, so it would be hand-authored.
*Fix:* name the single output path in the protocol and refuse any other;
stop the loop on the first call exception; have the gate file produced only
by code from hash-bound reviewer files.

## Should fix

- **S1. Unequal gate exposure.** The support paragraph is identical in both
  prompts, but atoms carry three extra judged list fields, and the one
  calibration miss was an atom condition. Apply the threshold per
  representation and report flagged items by field type.
- **S2. Single preparation draw in the decision rule.** Six calls replicate
  generation from one artifact. Say that a lead is a lead for this prepared
  artifact and that any replication must redraw preparation.
- **S3. Inheritance without hashes.** Task, grammar, pack and the random
  programs were checked identical to the v5 plan, but the protocol lists no
  hashes, and the dependency list omits the reviewer instruction and the
  stage-0 result.
- **S4. Inventory count.** "four fixed baseline-control slots", but a smoke
  plan shows five entries including the identity control. State whether it is
  in the inventory and whether it can be a pick.
- **S5. Reviewer isolation** is stated for the task only. Add the calibration
  reports, the campaign-1 review and this protocol.

## Disclose

- Budget fits: about $7.30 for 24 generation calls plus about $0.70 for
  preparation, against $12. The only overrun path is B6.
- No leak from the campaign-1 review into the new preparation prompts was
  found; the change fixes an instrument and was not selected on any
  between-condition outcome, since campaign 1 produced none.
- The control group's pick is the comparator itself, so its difference is
  zero by construction; only the random groups can trigger the control check.
- G1 on final seeds is not mentioned, so a null cannot be told from "no gap
  on these seeds".
- The comparator was best of four on the selection seeds; four of five
  sources are abstracts; the root reviewer who adjudicated the disputed
  record is task-exposed.

Ready for the preparation call once B1 to B6 are fixed and the B3 offline
check passes.
