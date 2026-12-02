# Audit of the evidence-ID calibration round (recordwise-calibration-v5)

Date: 2026-11-19. Author: Claude, from an independent agent's read-only
audit at commit 17e153d. No network, model calls or training.

**The 16/16 result reproduces exactly. It shows less than it appears to.**

## Reproduced

- Own code, not their scorer: all 16 reviews have exact field coverage, valid
  window IDs, at most four references per field and sub-claim, and every
  field verdict equals the key.
- Every decoded quote is a verbatim substring of the rendered chunk, with the
  injected header absent.
- The window catalogue equals an independently built 300/50 grid in all eight
  packets and is built from the chunk text alone.
- Their scorer's output is byte-identical to the published summary; all
  hashes match the anchor receipt and the ledger entry.
- No answer-key label was found wrong.

## Weaknesses

**1. A keyword rule passes the same calibration without reading the source.**

| Baseline, no judgement of the source | Packets right | Fields right |
|---|---:|---:|
| Everything "supported", cite the first window | 4 of 8 | 28 of 32 |
| Claim contains exactly / fixed / exclusively / never → unsupported | 7 of 8 | 31 of 32 |
| Same, with never / exclusively → contradicted | 8 of 8 | 32 of 32 |
| A number in the claim is absent from the chunk → unsupported | 7 of 8 | 31 of 32 |

All four negatives sit in `conditions[0]` and each carries an absolutist word
or a number that no positive field has. The two-rule baseline was fitted
after seeing the key; the single-rule ones needed no tuning.

**2. The negatives are mostly not the subtle class.** One never mentions its
topic at all in the cited chunk; one directly contradicts a paper whose title
says "Online"; two hinge on a number absent from the chunk. The class that
broke earlier rounds, a number-free qualifier such as "fixed synchronization
interval", is not represented.

**3. "Mechanically valid" does not check relevance.** The decoder accepts any
valid window for a "supported" verdict. The repo's own decoder test passes
with every field "supported", the first window, and a stock reason. Also
accepted: a one-character reason reused everywhere; a field marked
unsupported while all its sub-claims are supported.

**4. The whole-chunk loophole is narrowed, not closed.** Four references per
sub-claim is enforced, but the number of sub-claims is not. The shortest
chunk has six windows; two sub-claims cover all of it. The reviewers did not
do this (one reference in 41 of 56 supported items, two in 13, three in 2).

**5. Sub-claim splitting is required by the instructions and unenforced.**
Only three of 16 reviews supplied sub-claim assessments.

**6. Window boundaries are untested.** Only spans of 51 characters or fewer
are guaranteed to fall inside one window; every key quote here happened to fit.

## Risks

- **Independence is declared, not evidenced.** On disk there are 16 bare
  review files with no reviewer ID, transcript or launch record. The agent
  names in the summary are synthesised by the scorer from file names. File
  times run in strict order a few seconds apart.
- **The earlier answer key sits in a sibling folder.** The packets themselves
  leak nothing, and no key was in the v5 folder at review time, but whether
  reviewers had file access is not recorded. The same eight packets were
  already reviewed in the previous round.
- **Hash checks are partly circular:** the scorer checks against a manifest in
  the same untracked folder.
- **The production guard still reads the first, failed calibration.** The v5
  README says paid execution stays blocked but does not say which calibration
  the guard reads.

## What the reviewers did well

Reasons were all distinct (72 strings). Unsupported and contradicted reasons
were specific in all eight cases. Cited windows were relevant: the key's
quote lies inside a cited window in 48 of 50 checkable cases.

## Bottom line

This round establishes that the ID-reference format removes
quote-transcription failures and that the bookkeeping reproduces. It does not
establish that reviewers discriminate subtle unsupported qualifiers, that
they are independent, or that cited windows are checked for relevance.

## What a stronger calibration needs

- Negatives of the number-free qualifier class, with no absolutist cue words,
  placed in varied fields; and positives that contain numbers and words like
  "fixed" that ARE in the chunk.
- A keyword baseline run on the key before any review; if it scores above a
  stated mark, the set is rejected as too easy.
- Fresh packets, not ones already reviewed.
- Launch records for reviewers written by the orchestrator.
- A relevance check that is at least a diagnostic: for "supported", whether
  the cited windows contain the claim's distinguishing terms.
