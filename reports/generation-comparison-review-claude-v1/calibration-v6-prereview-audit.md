# Pre-review audit of the v6 calibration fixture

Date: 2026-11-19. Author: Claude, from an independent agent's read-only audit
at HEAD 7118bb1, before any v6 review existed. The builder is untracked and
`results/` is gitignored, so nothing in v6 is pinned by a commit.

**Verdict: fit to run reviewers on, with caveats.** The key is right on all
six negatives and the v5 keyword exploits are gone. The set is smaller than
"48 labels" suggests, and three "supported" items could fail the all-match
pass rule for reasons unrelated to judgement.

## Checked and good

- 12 packets, 4 fields each, 48 labels: 42 supported, 6 unsupported.
  Negatives are spread across statement (2), inputs (1), outputs (1) and
  conditions (2).
- All six negatives confirmed by independent reading of the cited chunk.
  Four are the subtle class, two are blatant. None uses a number.
- The paired "fixed synchronization interval" claim is byte-identical in two
  packets; one chunk states it verbatim, the other clearly does not.
- All 24 unique positive claims were read against their chunks; the six
  number-bearing ones are present in a single window.
- Pre-specified baselines do not beat chance (all-supported is 6 of 12
  packets): conditions-unsupported 2 of 12; cue words 6 of 12; absent number
  6 of 12; any single field index 1 to 2 of 12. Codex's three baselines
  reproduce.
- Packet IDs are opaque; nothing label-bearing is inside `reviewer-inputs/`.

## Caveats, most important first

1. **Effective sample is 30, not 48.** Each negative packet is a copy of a
   positive packet with one field swapped. Unique (claim, chunk) items: 24
   supported and 6 unsupported, from six chunks. Eighteen supported labels
   are verbatim duplicates.
2. **Seeing more than one packet nearly solves it.** "This value appears in
   only one packet citing this chunk" finds all six negatives (44 of 48
   fields, 8 of 12 packets); with a missing-token rule, 47 of 48 and 11 of
   12. The set is only meaningful if each reviewer sees exactly one input file.
3. **The key sits one directory above the reviewer inputs,** with the key
   audit, the baseline scores and the freeze. A sibling draft folder labels
   19 of the 24 positive claims.
4. **Three supported items invite a defensible "indeterminate".** One
   statement names "SNI-GNN" where the chunk says only "our approach"; one
   (in two packets) names "Sancus^q" where the chunk renders the name as
   `Sancus"Equation missing"`; one input is supported only by inference from
   an equation. The pass rule is all 96 verdicts matching.
5. **Two verdict classes are untested:** no contradicted labels and no
   unknown fields.
6. **No scorer exists for v6.** The existing one hard-codes eight packets and
   an older key format. The key has no expected evidence IDs, so citation
   correctness is not calibrated.
7. **A weaker lexical signal remains.** Every negative has at least one
   content word absent from its chunk, against 17 of 42 positives. Rules
   tuned on the key reach 8 to 10 of 12 packets within one packet. With 12
   packets, 9 of 12 is not clearly above chance.
8. **Ten of the 24 positive claims were already reviewed** in earlier rounds
   with the same chunks. No negative was.
9. **The last four packets are all negative.**
10. One supporting sentence straddles a window boundary and needs two
    references. The four abstract chunks have six windows, so four references
    cover about 75% of each.

## Cheapest fixes before running

- Give each reviewer exactly one file; move the key, audit, baselines and the
  draft folder out of the parent directory.
- Fix or re-key the three referent and inference positives.
- Write the v6 scorer before any review exists.

---

# Read of the actual v6 run

Date: 2026-11-19. Same agent, read-only, after Codex ran 24 reviews. The run
completed before the pre-review audit above was delivered.

**Codex's numbers reproduce.** Own code: all 24 verdict maps match the key
(96 of 96 fields); 23 of 24 reviews pass the frozen decoder; the run reports
itself as failed under the frozen rule ("All 24 raw reviews mechanically
valid; each of 96 field verdicts matches … No repair or replacement").

**The one failure is a format slip.** Review 11a adds a `subclaim_id` key.
That is the only reason the decoder rejects it; with the key dropped in
memory it passes with identical verdicts and references, and its content is
ordinary next to 11b.

**Judgement evidence.**
- All six negatives were caught by both reviewers, with reasons specific to
  the missing qualifier in all 12 cases.
- The paired fixed-interval claim: both reviewers "unsupported" on the chunk
  that lacks it, both "supported" citing the one window that states it.
- The decisive source text lies inside the cited windows for 83 of 84
  supported verdicts; the one miss is a partial citation.
- Both reviewers cited both windows for the sentence that straddles a
  boundary.
- All six reviews of compound items supplied sub-claim assessments.
- No review cites four windows; 66 fields cite one.
- No reason mentions another packet, the key, or calibration.

**What weakens it.**
- **The two reviewers are near-duplicates.** Reference sets are identical on
  41 of 48 fields and two reason strings are verbatim identical across the
  pair. The 24 reviews are roughly 12 independent observations.
- **Launch receipts were written after the reviews** (two batches, each after
  the reviews they describe) and record a tool name, a task name and an input
  hash, with no timestamp, no prompt, and nothing on whether a reviewer got
  one file or a directory. They cannot show what a reviewer saw.
- **The answer key, key audit and baseline scores sat in the parent of the
  reviewer inputs throughout.** Nothing in the outputs suggests they were used.
- **Referents were not checked strictly.** All six relevant reviews accepted
  "SNI-GNN" and "Sancus^q" as supported without comment, and one said the
  text "explicitly says Sancus^q", which it does not.
- **No v6 scorer is in the repo;** the evaluation came from uncommitted code.
  The freeze precedes the first review by 31 seconds on file times only and
  was committed after the run.
- No contradicted or unknown items; 30 unique items from six chunks; ten
  positives seen in earlier rounds.

**What the run establishes.** On this set the reviewer separates all six
planted unsupported qualifiers from 24 distinct supported claims, including
an identical claim on two chunks, while cheap baselines sit at chance; it
cites the right windows; the strict gate failed on one format deviation and
was reported as failed.

**What it does not establish.** Reviewer independence; isolation from the
key; behaviour on contradictions or unknowns; strictness about unresolved
names; any accuracy figure for a wider population.
