# Audit of the campaign-2 preparation lifecycle at commit 042286f

Date: 2026-11-19. Author: Claude, from an independent agent's read-only audit.
All reproductions ran against a `git archive` of the commit in scratch space
with a stub client. No network, no real client, no repo writes. The working
tree was already ahead of the commit in three files during the audit; where
that changes a finding it is noted.

**Summary.** The lifecycle fails closed against accidents in its normal path.
It does not survive interruption cleanly, its state can be changed by deleting
files, and the review gate and the calibration guard both accept inputs that
contain no judgement. Cost accounting holds.

## Defects (each reproduced)

1. **Calibration guard trusts two booleans in an unbound file.**
   `require_calibration_ready()` (`scripts/generate_causal_campaign2.py:32-43`)
   reads `criterion_pass` from `reports/chunk-field-calibration-v1/score.json`.
   No committed scorer produces that file and it is not a plan dependency.
   Flipping the two booleans on a scratch copy makes the guard pass while every
   other check still passes. It is checked before any client is built, and it
   currently blocks.
2. **The review validator accepts reviews with no judgement.**
   `validate_draw_review` (`scripts/prepare_chunk_representations.py:169-220`)
   checks only a non-empty reason and a quote that is a substring of a
   same-source chunk. Both reviewers stamping every item `reason='ok'` passes
   with the whole chunk as the quote, and with a one-character quote. The
   working tree now rejects a quote from an uncited chunk; the other two still
   pass. This is the calibration failure mode, unguarded.
3. **Reviewer distinctness is one string.** A byte copy of reviewer A's file
   with only `reviewer_id` changed is accepted as reviewer B and locks a draw.
   Reviews bind the representation's content hash, not the draw index or plan.
4. **Interruption leaves no stop and lets the other kind spend.**
   `execute_draw:97` catches `Exception` only. A `KeyboardInterrupt` during a
   call, or a missing API key (`SystemExit`), leaves a draw directory with no
   record, no failure and no stop file. That kind is stuck; the other kind
   then made a paid call in the reproduction.
5. **The global stop is one deletable file.** `_locked:36` checks only that
   `campaign-stop.json` exists and never re-derives the stop from recorded
   failures. After a provider failure or an exhausted kind, deleting it lets
   the other kind make a paid call.
6. **Locks and failures can be rewritten by deleting state.** After a recorded
   fail, deleting `decision.json` and replacing the two review files returns
   `locked` for that draw. After a lock, deleting the selection, decision and
   reviews and writing a failing review moves the lock to the next draw.
   Deleting a failed draw's directory and call record lets the same index be
   requested again. Writes are exclusive-create but not atomic, so a crash
   mid-write leaves a truncated file that someone must delete, which is this
   path. `results/` is gitignored, so nothing anchors the state.

## Risks to disclose

- Renaming the canonical directory aside and re-planning gives a fresh
  directory cap and draw 0; a second checkout gets its own phase ledger.
- A generation-stage provider failure writes an incomplete inventory and no
  stop file, and returns `{"status":"generated"}`.
- The test fixture pack is gitignored, so the suite does not reproduce from
  the commit alone.

## Holds

- A missing, malformed, wrong-schema, wrong-hash or single review raises; no
  decision is written and the next draw is blocked (until someone replaces
  the file, see 6).
- Draw index bounded 0–2; prior draws need recorded failures; a locked kind
  refuses another draw; runs are serialised by a lock.
- Both paid paths use the shared client with the $3 preparation and $12
  campaign caps and the $30 ledger. The old preparation entry point is disabled.
- Cost: reservation before request, receipt replaces it, failed calls keep it.
  Worst case from the code's own function: six preparation draws $2.10, 24
  generation calls $7.00 to $7.98, total at most $10.07 of $12.00.

## Tests

Removing one check at a time and rerunning the 24 campaign-2 tests: 11 of 16
removals survived. Not caught: canonical-path check, `generate()` skipping the
lock, already-selected check, prior-draw-failed check, upper draw bound,
reviewer distinctness, review-to-representation hash binding, decision
review-hash check, first-pass loop, quote-in-chunk check, field coverage.
Caught: calibration guard, stop-file check, exhaustion stop, provider-failure
stop, both-reviewers-must-pass. Nothing tests interruption, schema-failure
stop or deleted state. One new working-tree test is vacuous (a one-record
review trips the count check first).

## Fix order before any paid call

1. Compute calibration readiness from the reviewer files and scoring key with
   a committed scorer; bind its inputs by hash. (Defect 1)
2. Make the review validator reject what calibration showed: chunk-sized
   quotes at minimum; record boilerplate rate as a diagnostic. (Defect 2)
3. Catch `BaseException` around the call and write a stop; derive the stop
   from recorded failures rather than one file. (Defects 4, 5)
4. Bind each review to draw index and plan; require a reviewer provenance
   field that cannot be satisfied by copying a file. (Defect 3)
5. Anchor lifecycle state: an append-only, hash-chained event log that every
   step verifies, so a deleted file is detected. (Defect 6)
6. Tests for each removed check above.

---

# Re-audit at commit 4d0ce73 (before/after)

Date: 2026-11-19. Same agent, same attack script, a `git archive` of the new
commit, stub client only. HEAD equals the commit for every tracked file read.

## Before/after

| Attack | 042286f | 4d0ce73 |
|---|---|---|
| Delete decision, rewrite reviews | fail became lock | blocked (journal artifact binding) |
| Copy of reviewer A with `reviewer_id` edited | locked | blocked (slot context) |
| Same copy with `context.slot` also edited | n/a | **still locks** |
| Draw-0 review reused for draw 1 | locked | blocked |
| Whole-chunk quote, all reasons "ok" | passed | **still locks** (acknowledged as open) |
| One-character quote | passed | **still locks** (acknowledged as open) |
| Quote from an uncited chunk | passed | blocked |
| KeyboardInterrupt / missing key during a call | no stop, other kind paid | blocked, even with the marker deleted |
| Delete stop marker after failure or exhaustion | other kind paid | blocked |
| Flip `criterion_pass` in `score.json` | guard passed | blocked (scorer ignores the flags) |
| Delete selection, decision, reviews to move the lock | lock moved | blocked |
| Delete a failed draw and its call record | index re-requested | blocked |
| Canonical directory replaced by a symlink to a fresh plan | draw 0 again | not blocked; only the $30 phase cap applies |

## New mechanisms

**Journal.** Deleting it or truncating its last line is detected. Removing
the trailing entry together with the artifact it records is not: a recorded
fail becomes a locked draw, a lock moves to the next draw, and three recorded
failures become a lock on the third draw. The head hash is anchored nowhere
outside the campaign directory. Codex states this limit in the module.

**Scorer.** It still correctly fails the real calibration files. But the
reviewer files, the scoring key and the answer key are untracked and sit in
one folder; reviewer files are bound to nothing until a plan exists. Changing
two verdict strings passes the guard, and reviewer files generated by script
from the inputs and key, with no reasons or quotes, pass it.

**Guard ordering and budget fix** hold.

## Regression

A crash between writing an artifact and appending its journal entry wedges
the whole campaign: every later call fails with "uncommitted or deleted
journal history" and no stop is written. At 042286f a rerun recovered. The
only way out is deleting the artifact by hand, which is the same edit as the
undetected attack above.

## Tests

Removing one check at a time across 57 tests: of the original 16 removals, 10
still go unnoticed (was 11). Of 24 removals of new checks, 11 go unnoticed,
including the uncommitted-history check that is the only thing detecting a
deleted journal, the journal chain link, and "both reviewers must pass" in
the scorer. Total 21 of 40.

## Remaining before a paid call (apart from the reviewer-judgement problem)

1. A recovery path for the write-then-journal crash window that is not a
   manual deletion.
2. An anchor for the journal head outside the campaign directory, for example
   one line per event in the phase ledger.
3. Calibration reviewer files committed and bound by hash before the key is
   readable to whoever produces them.
4. Tests for the 21 surviving removals.

---

# Third pass at commit c72c2b2

Date: 2026-11-19. Same agent and scripts, `git archive` of the commit, stub
client and a scratch ledger.

**Crash regression: fixed.** Kills at every reachable boundary of
`record_review` (pass, fail, exhaustion) and `select_pair`, 60 kill points in
two modes: a plain rerun gave the same verdict or lock every time, with no
extra client call. A partial journal tail is restored byte for byte.

**Tampering inside the campaign directory: now detected** for all seven
journal attacks, via the ledger anchor.

**Still open**

1. **The test suite writes to the live phase ledger.**
   `tests/test_campaign2_lifecycle_adversarial.py` does not patch the anchor,
   so each run adds chains to
   `results/improvement-phase-2026-11-16/budget.json`. I confirmed 14
   `campaign2:` chains there from temporary test directories, alongside the
   real calibration chain. Money fields are intact (cap 30.0, charged
   5.035228), but every test run rewrites the money file, and with no ledger
   present the tests would create a fresh one.
2. **Two kill windows in `execute_draw` wedge without a stop marker.** After
   `draw_started` is anchored and before the provider call: permanent block
   with zero calls made. After a completed call and before `draw_completed`
   is anchored: permanent block and a valid paid result is discarded.
3. **One unauthenticated ledger key reopens every journal attack.** Editing
   `audit_heads[...]` to match a rewritten journal makes fail-to-lock, moving
   the lock, and undoing exhaustion pass again, and lets a crafted pending
   intent be "recovered" into a decision. No money field needs touching.
   Codex's recovery document states this limit.
4. **A canonical path replaced by a symlink to a fresh plan** starts a new
   chain and requests draw 0 again.
5. **An accidentally deleted committed artifact** blocks permanently although
   its bytes are in the completed intent.
6. **Unchanged from before:** reviewer B as a copy of A with two strings
   edited; whole-chunk and one-character quotes; calibration readiness
   producible by editing two verdicts or by script; the five calibration
   files untracked.
7. **Tests.** Removing one check at a time: the same 21 of the earlier 40
   removals still go unnoticed, and 7 of 13 removals of new checks do,
   including the check that compares the journal with the ledger anchor.
   Total 28 of 53.

**Verdict.** Acceptable for ordinary crashes and accidental edits inside the
campaign directory. Before any paid call: stop the tests writing to the live
ledger, and narrow or disclose the two `execute_draw` kill windows.

---

# Fourth pass at commit 17e153d (preparation-call kill windows and receipt recovery)

Date: 2026-11-19. Same agent and scripts, `git archive` of the commit, stub
client, scratch ledger only. No regressions against the third pass.

**Kill windows: acceptable for ordinary crashes.**

| Window | c72c2b2 | 17e153d |
|---|---|---|
| After `draw_started` anchored, before the provider call | permanent block, no stop marker | terminal stop with marker |
| During the call, no receipt or a pending receipt on disk | not tested | terminal stop, not resent |
| Call complete, before `draw_completed` anchored | permanent block, paid result discarded | recovered from the receipt, no resend (hard kill); stopped and result discarded (in-process exception) |
| After intent anchored | recovered | recovered |

A recovered draw still needs both reviews. The hard-kill versus exception
asymmetry in the third row is safe but not documented.

**Receipt recovery: adopts a hand-written receipt.** Recovery checks only
`status == "complete"`, the request, and the request hash, then re-validates
the content schema. It does not consult the ledger, a response ID or the cost.

| Ledger state for that call | Receipt accepted | Provider calls | Ledger afterwards |
|---|---|---|---|
| No reservation | yes | 0 | nothing charged |
| Pending reservation | yes | 0 | stays pending at the reserve amount; never reconciled |
| Already reconciled | yes | 0 | unchanged, no double charge |

- A receipt written by hand ("HAND-WRITTEN CLAIM NEVER PRODUCED BY ANY MODEL")
  became draw 0 with no call and no reservation, and two fixture reviews
  locked it.
- Draw 0's receipt copied to draw 1's filename is adopted as draw 1: the
  request is identical across draw indices of a kind.
- The phase cap is never understated for a real call. The per-directory
  campaign cap can be: it reads the cost from the receipt file, and an
  edited-down cost is then hash-bound by recovery.
- Rejected correctly: the other kind's receipt, a truncated receipt,
  schema-invalid content (each a terminal stop).
- By reading only: the client returns a pre-existing complete receipt as a
  cache hit before reserving, so a receipt planted before the call would also
  be adopted.

**Minimal binding check.** Before materialising, compute the ledger ID the
client uses (resolved receipt path plus request hash) and require: the ID
exists in the phase ledger; its reserved amount equals the recomputed
reserve; if reconciled, ledger amount and receipt ID equal the receipt's cost
and response ID; if pending, the receipt's cost does not exceed the reserve.
That rejects the fabricated, copied and edited-cost cases and still recovers
a legitimate kill before reconcile. It cannot detect content swapped under a
genuine pending reservation.

**Ledger isolation: confirmed** across 14 test modules (91 tests), live
ledger hash unchanged after each. The live ledger holds 16 chains in total:
14 historical test chains, as the recovery document states, plus two
intentional calibration anchors. (An earlier version of this note wrongly
called all 16 test chains.)

---

# Fifth pass at commit 29f8c08 (receipt binding)

Date: 2026-11-19. Same agent and scripts, `git archive` of the commit, stub
client, scratch ledger. Live ledger hash unchanged. Kill matrix identical to
the fourth pass.

**Fixed.** A receipt with no matching reservation is rejected and stops the
campaign: fabricated receipt, draw 0 copied to draw 1, receipt planted before
the call (client cache path). A reconciled reservation must match the
receipt's cost and response ID. Cost above the reserve, non-finite or
negative cost, missing usage and a bare receipt are rejected. A legitimate
pending reservation is recovered with zero calls and reconciled exactly once,
including across three repeated recoveries and three kills between reconcile
and journal append. Rejected receipts leave the reservation charged.

**One loss of conservativeness.** Under a genuine pending or unknown
reservation, recovery now reconciles the phase ledger to whatever cost the
local receipt file states. A receipt cost edited to 0.001 moved the ledger
from 0.349584 to 0.001; at 17e153d it stayed at the reserve. A receipt
swapped during a call (the window is the call's duration, up to 180 seconds)
is adopted the same way. The validator's docstring concedes it cannot detect
content swapped under a matching reservation.

*Narrow fix:* when recovery finds a pending or unknown reservation, keep the
charge at the reserve. Only the client's own completion path has the
provider's figure first-hand, and the budget module's stated rule is that
only a verified provider receipt may replace a reservation.

**Also:** deleting a generation receipt under-counts the per-directory
campaign cap (generation receipts are not journalled); the phase ledger stays
correct and a resend is refused.

**Verdict.** Acceptable for ordinary crashes and misplaced or copied files.
The reconcile-down from an editable local file should be removed or
disclosed before a paid call.

---

# Sixth pass at commit 7118bb1 (includes 80d6a4c)

Date: 2026-11-19. Same agent and scripts, scratch ledgers only. No
regressions: kill matrix and attack table identical to the fifth pass.

**Fixed.** Recovery of a pending or unknown reservation keeps the full
reserve (0.349584) and marks it unknown; an edited-down receipt cost or a
receipt swapped during a call no longer moves the ledger. Live completion
through the client reconciles down exactly once. Idempotent across three
reruns and three kills before the journal append.

**Deletion accounting.** For new reservations, deleted preparation and
generation receipts are still counted against the campaign cap, and
re-requesting a deleted case is refused. Reservations made before this commit
carry no receipt path and are not counted when their receipt is deleted: all
47 existing reservations (5.035228 in total) are of that kind, and none is in
the campaign-2 directory. A missing receipt adds to spend; it blocks the next
call only when the cap is reached.

**Worst case with every preparation draw held at full reserve:** preparation
2.097 (cap 3.00); 24 generation calls 7.977; directory total 10.074 (cap
12.00); phase ledger 15.11 (cap 30.00). No cap is exceeded and nothing wedges.

**Guard ordering after the adapter wiring.** The calibration guard still
precedes any client on both paid paths, and the new export runs under the
same lock.

**Open.**

1. **The generation gate does not require the new review format.** A lock
   built entirely from old-format reviews, with no reference-slot directory,
   went through pair selection and produced the 124-row inventory. The gate
   takes the new branch only when both reviews carry the new schema
   (`scripts/generate_causal_campaign2.py:224-229`) and otherwise falls back
   to the old validator, which is the one shown to accept reviews with no
   judgement.
2. `tests/test_receipt_budget_binding.py:98` constructs the client without
   patching the key. With no key it exits; whether it can make a network call
   when a key is present was not verified.
3. The live ledger gained one chain head between the fifth and sixth passes
   (17, money unchanged), with calibration-freeze events. Not caused by the
   audit; presumably the v6 calibration anchor.

**Verdict.** Acceptable for ordinary crashes, misplaced or copied receipts,
and deleted receipts under new reservations. Item 1 should be closed before
a paid call.

---

# Final delta before the first paid preparation call (63c8e24 / d2fbc8f; plan and budget rechecked at 78875a6)

Date: 2026-11-19. Same agent, scratch copies of the plan, calibration
directory and ledger. Live ledger hash unchanged. Lifecycle, guard and
review-format behaviour was exercised at d2fbc8f (same code as 63c8e24);
only the preparation prompt changed in 78875a6, and the plan check and
budget numbers were rerun there.

**No code blocker in lifecycle, budget or guard paths.** Three things to
settle or disclose before the call.

1. **The guard passes, so paid work is enabled, while the assessment it
   relies on returns `production_authorized: False`.** The guard
   (`scripts/generate_causal_campaign2.py:32-41`) tests the status string and
   the 24/24/24 v2 counts and does not read that field. `assess` returns that
   status on every path that does not raise, so the real test is "did not
   raise and v2 is 24 of 24". The module docstring still says it is separate
   from the paid-campaign guard. `readiness-record.json` states the policy:
   `campaign_policy_accepts_retrospective_basis: true`.
2. **`execution-freeze.json` is stale:** it records commit 63c8e24 and plan
   hash `7b290d4b…`; the regenerated plan is `87e4a732…` at 78875a6.
3. **Two byte-identical review slots now lock a draw.** Copying slot a's
   twelve raw reviews into slot b locked. At 7118bb1 an identical file was
   rejected. Reviewer IDs are assigned by code and raw outputs are not
   compared.

**Guard tampering.** Single-file edits, a deleted review, a consistent
rewrite of key, reviews, freeze and evaluation without the ledger: all
blocked. The same rewrite plus the ledger audit head: passes (the
acknowledged limit). Calibration inputs are hash-bound in the plan (67 of 93
dependencies) but gitignored.

**Review formats.** Old-format reviews are rejected by `record_review` and
the generation gate. A new-format draw locks only when both slots support
every record. Known limits unchanged: a review with every field "supported",
the first window and the reason "ok" locks; two sub-claims can cite every
window of a short chunk.

**Budget on the regenerated plan.** Caps 3.00 / 12.00 / 30.00. Reserve per
preparation draw 0.3524; six draws 2.114; 24 generation calls 7.975;
worst-case campaign total 10.090; phase ledger 5.035 now, 15.125 after the
worst case. The canonical path is enforced and the directory holds only plan
files.

**Regressions.** None in the kill matrix or receipt cases. The ledger-edit
journal attacks were not rerun in the new review format; the journal code is
unchanged.

**Parser v2.** On the 24 real reviews its output equals strict output with
`subclaim_id` stripped. It accepts only that key, inside a claim assessment,
as a non-empty string of at most 100 characters. Everything the strict parser
rejected for semantic reasons is still rejected.
