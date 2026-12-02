# Review of `end-to-end-representation-comparison-draft.md`

Date: 2026-11-19. Author: Claude, from an independent agent's read-only
design review at commit 06aaaeb. Nothing was run. The draft's history numbers
were checked against the campaign-2 outcome file and hold.

**Verdict: not ready for a paid call.** The draft is a design memo, as it says
itself. Six items must be written down first; all are free. It is far more
likely than campaigns 1 and 2 to reach generation, because both stop
mechanisms are gone. The remaining risk is that the result cannot be read
for atoms.

## Blocking

**B1. The prose arm does not exist and its origin is conditional.** "If a
matched prose artifact is generated, it is frozen independently…". The atom
artifact is a draw whose review is already known; the prose would be drawn
after that. Nothing says the prose prompt is the one frozen in campaign 2 or
that the draw is used whatever its review says.
*Fix:* atom draw 0 as it is, plus exactly one prose draw from the campaign-2
prose prompt at its frozen hash, used unconditionally, no second draw.
Disclose that the decision to proceed came after seeing the atom review.

**B2. The "as-prepared" estimand is degenerate.** "calls are grouped by the
recorded preparation status and support counts" against "One shared artifact
per arm precludes estimating a fidelity/performance relation". All six calls
in an arm share one artifact, so grouping by status is grouping by arm. This
is where fidelity could be read either way afterwards.
*Fix:* delete it. Fidelity is one fixed per-arm table, written and hashed
before generation.

**B3. Nothing separates a win from unsupported content, and the null already
has an exit.** "pass raw, atom and prose inputs to the generator even when
support review reports failures" and "a null caused by widespread preparation
failure is reported as such". If atoms win it reads "useful despite defects";
if they lose, "preparation failure".
*Fix:* define the fidelity numbers (fields judged, flagged by either
reviewer, flagged by both, by field type, missing reviews). Label any lead in
a prepared arm "lead for this as-produced artifact, which contains N flagged
fields". Print flagged fields beside each positive pick. Remove "caused by":
a null is a null for this artifact.

**B4. The decision rule is referenced, not frozen, and weaker.** "at least
three distinct positive source-arm calls" can be read as pooled over three
source arms (3 of 18); campaign 2 required three in the same condition (3 of
6). Rows for task-only 2 and 3, source 1 or 2, no eligible call, low
precision and closure are dropped. No row says what counts for or against
typed atoms.
*Fix:* reproduce campaign 2's table verbatim with its hash and "per
condition". Add atom rows: atoms ≥ 3 with prose and raw ≤ 1 is a lead for
this atom artifact; all three source arms ≥ 3 is a source lead with no
typed-structure reading; prose or raw ≥ 3 with atoms ≤ 1 counts against this
atom artifact. Bind task, grammar, inventory, random seed, control selection,
picker and evaluator by hash.

**B5. The generator model is unnamed.** A stronger-decoder run decided after
an Opus null would be a retry under another name.
*Fix:* choose now. Either one named decoder for all four arms, or a crossed
design: same artifacts and call order under both decoders, the rule applied
per decoder, disagreement labelled in advance "decoder-dependent, no
representation reading". Never vary the decoder by arm. Preparation stays on
the model that made the existing atom artifact. Cost note in the repo:
about $11.80 for 24 stronger-decoder calls; both decoders plus one prose draw
come to roughly $20 against $24.86 remaining.

**B6. No cap, attempt definition or failure handling.** "No budget has been
allocated", "a new phase-ledger chain".
*Fix:* a numeric cap and one output path; the chain lives inside the shared
ledger and every call is charged, own-key calls included; a provider error
stops spending with no retry; a truncated response is kept as invalid slots;
a model change or second directory is a new campaign; state whether the
other arms run if one prepared arm is unavailable.

## Should fix

- The reviewer instrument for the new prose draw: same instruction at its
  hash, two reviewers per record, a malformed output recorded as missing with
  at most one identical re-request applied to both arms, and no review
  outcome able to stop or alter generation.
- "never copied into a selected-preparation slot" against "copy its atom
  artifact": say the bytes are copied with their hash and labelled
  "unselected, gate-failed draw 0".
- State that the 24 random and 4 control slots are inherited and frozen.
- Restate blindness: preparation blind to the task, no measured result in any
  prompt.
- "it can show whether the complete pipelines differ" should be "it can
  describe".

## From the adjudication (see campaign2-flag-adjudication.md)

The six flagged atom fields are reviewer flags. Independent reading finds two
real errors, both flagged by both reviewers; three reviewer false flags and
one rule ambiguity, all flagged by one reviewer only; ten of twelve atoms
clean on support. For this design: report "flagged by both" as the primary
fidelity number, and treat `unknowns` separately, since that is where the
single-reviewer flags concentrate.
