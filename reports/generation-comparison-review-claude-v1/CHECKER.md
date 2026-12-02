# parity_check.py: usage and limits

Date: 2026-11-18. A read-only integrity checker for the generation-comparison
pilot. Standard library only. It opens no network connection and calls no model.
The `pack`, `atoms` and `prompts` checks write nothing: every report goes to
stdout as JSON. Only `receipt` writes, and it writes exactly one new file.

Exit status: `0` all checks passed, `1` at least one check failed, `2` the
inputs could not be read or the command line was wrong. Every report starts
with `check`, `ok`, `failures` and `warnings`, followed by `argv` (the
arguments the run was given), `checker` (path and sha256 of `parity_check.py`)
and `inputs` (path, sha256 and role of every file the run read).

```
PY=/Users/altaiavdil/Proga/research/experiments/alien-science/.venv/bin/python
cd /Users/altaiavdil/Proga/research/experiments/alien-science/upstream
D=reports/generation-comparison-review-claude-v1
PACK=results/gnn-useful-proposal-v1/pack.json

$PY -B $D/parity_check.py pack $PACK --root results/gnn-useful-proposal-v1
$PY -B $D/parity_check.py atoms $PACK ATOMS.json
$PY -B $D/parity_check.py prompts $PACK --task-only T.txt --raw R.txt --atoms A.txt --distill D.txt --require-all
$PY -B $D/parity_check.py pack $PACK --exclude-file $D/sni-header-exclusion.example.json
$PY -B $D/parity_check.py atoms $PACK ATOMS.json --exclude-file EXCLUSIONS.json
$PY -B $D/parity_check.py atoms $PACK ATOMS.json --rendered-view VIEW_DIR
$PY -B $D/parity_check.py atoms $PACK ATOMS.json \
    --rendered-from-module scripts/prepare_matched_representations.py:render_source_context
$PY -B $D/parity_check.py atoms $PACK ATOMS.json --rendered-from-module ... \
    --expect-largest 4 --expect-others 2 --expect-total 12 \
    --min-evidence 1 --max-evidence 4 --unique-chunks --max-quote-chars 800 > atoms-report.json
$PY -B $D/parity_check.py receipt --out receipt.json pack=pack-report.json atoms=atoms-report.json
cd $D && $PY -B -m unittest -v test_parity_check      # 100 tests, synthetic fixtures in temp dirs
```

## pack

Reports source and chunk counts, per-source characters and share of the pack,
sha256 of every chunk text, the recorded digest against a recomputed one
(same canonical JSON as `generation/sourcepack.py`), sha256 of the canonical
whole pack and of the file bytes, and sources grouped by the pack's
`evidence_level` field. If the pack has no `evidence_level`, the report says
"not recorded" and does not guess.

Fails on: digest mismatch, a chunk naming an unknown source, a source with no
chunks, duplicate IDs, recorded counts that disagree with the chunk text.
Warns on: truncation fields set, non-adjacent chunks, one source over half the
pack, forbidden-pattern hits inside the pack text itself.

`--root DIR` also hashes each source file on disk against `content_sha256`
and checks that the chunks rebuild the file.

`--exclude-file FILE` verifies a non-quotable-span file against the pack (see
below) and adds an `exclusions` block: each entry with where it was found,
and per source `chars`, `excluded_chars` and `quotable_chars`. An invalid
entry fails the pack check.

## atoms

For each atom: is `source_id` in the pack, and does each quote occur in that
source's pack text? Results are split into `exact`, `whitespace_normalised`
(equal only after collapsing whitespace runs to one space) and `miss`, plus
`missing_source_id`, `empty_quote` and `malformed`. Also reported: atoms per
source, pack sources with no atoms, and the fraction of pack characters
covered by quotes (union of spans, so overlaps are counted once).

Input may be JSONL, a JSON list, or a JSON object with the list under
`atoms`, `distillations` or `records` (override with `--records-key`). So the
same subcommand checks the evidence quotes of a distillation file.

| Flag | Default | Meaning |
|---|---|---|
| `--source-field` | `source_id` | field holding the source ID |
| `--quote-field` | `source_quote,evidence.quote` | candidate paths, first present wins; a dotted path fans out over lists |
| `--chunk-key` | `chunk_id` | if the object holding a nested quote has this key, the quote must be inside that chunk |
| `--id-field` | `id` | echoed in the report if present |
| `--hash-field` | `source_hash` | compared with the pack `content_sha256` if present; warning unless `--strict-hash` |
| `--allow-whitespace` | off | whitespace-only matches become warnings |
| `--require-all-sources` | off | a pack source with no atoms becomes a failure |
| `--min-quote-chars` | 20 | warn about shorter quotes |

| `--exclude-file` | none | non-quotable spans; a quote overlapping one fails |
| `--rendered-view` | none | match quotes against a directory of per-source text files instead of the pack |
| `--rendered-from-module PATH:FUNC` | none | match quotes against what `FUNC(pack)` returns |

`--exclude-file`, `--rendered-view` and `--rendered-from-module` are
alternatives; giving two is a usage error (exit 2). The report field
`match_mode` is `pack_chunks`, `rendered_view` or `rendered_from_module`, and
`match_mode_note` says in words what was matched.

The two default quote paths cover the old catalogue (`source_quote`) and the
nested layout in `scripts/prepare_matched_representations.py`
(`evidence[].quote` with `chunk_id`), as that script stood on 2026-11-18.

A source's text is its chunks joined by a newline when their line numbers are
adjacent, which is how the packer split them. A quote may therefore span a
chunk boundary. Chunks separated by omitted lines are never joined.

### Quota and evidence limits

All off by default. They apply to whichever record list the file holds, atoms
or distillations.

| Flag | Meaning |
|---|---|
| `--expect-per-source SPEC` | records expected per source, e.g. `sni-method=4,*=2`. A source not named, with no `*` default, is not checked. An ID not in the pack is a usage error |
| `--expect-total N` | records expected in the file, counting malformed records and records naming an unknown source |
| `--expect-largest N --expect-others M` | `N` for the source with the most quotable characters, `M` for each other source. Given together; an alternative to `--expect-per-source` |
| `--min-evidence K`, `--max-evidence K` | bounds on evidence quotes per record |
| `--unique-chunks` | within a record, no chunk ID twice, and every evidence entry must declare one |
| `--max-quote-chars K` | no quote longer than `K` characters |

`--expect-largest` takes "largest" from the text being matched: pack chunk
text minus any `--exclude-file` spans, or the rendered text in either
rendered mode. The count per source is in `quotable_chars_per_source`. A tie
for largest fails and asks for an explicit spec. It is a usage error with a
render function that returns one string.

A quota failure prints the whole table (`quota.per_source`: expected, actual,
quotable characters). Evidence-limit breaches are listed in
`evidence_limit_violations` with the record, the rule and the detail. A
record whose evidence list is empty has no quote to check and fails as
`malformed` whether or not `--min-evidence` is given.

### Non-quotable spans: `--exclude-file`

Some pack text is not source text. The first line of `sni-method` is a header
written by `prepare.py`. An exclusion file names such spans so that no
evidence quote can rest on them. It applies to every quote the subcommand
reads, so distillation evidence is covered the same way as atoms.

The file is a JSON list (or an object with an `exclusions` list). Each entry:

```json
{"chunk_id": "sni-method:chunk:0001",
 "text": "Selected Section IV only; figures omitted; equations from HTML alttext.",
 "sha256": "73c5833ed36910bb7ec8a4e844d82485c89ab0cd9ffbc28693bb7939e7c3b037"}
```

- `chunk_id` or `source_id` (or both, if they agree) says where to look. With
  `chunk_id` only that chunk is searched; with `source_id` the whole source.
- `sha256` is of the UTF-8 bytes of `text`. Other keys are ignored.
- The run fails if the hash does not match, the chunk or source is unknown,
  or the text does not occur there. A rejected entry is not applied.
- Every occurrence of the text in its scope is excluded. More than one
  occurrence is warned about.

A quote fails with status `excluded_overlap` when its matched span shares at
least one character with an excluded span. That holds for whitespace-normalised
matches too, using the span of original text the match covers, and
`--allow-whitespace` does not rescue it. A quote that starts on the character
after an excluded span passes. If the quote text occurs more than once, an
occurrence clear of every exclusion is used; it fails only when all
occurrences overlap one. A quote whose verbatim occurrences are all excluded
is not retried in whitespace-normalised form. `exclusion_violations` lists the record, atom ID,
quote index, matched span and the index of each exclusion hit. Excluded
overlaps are counted apart from `exact_matches`,
`whitespace_normalised_matches` and `not_matched`.

`sni-header-exclusion.example.json` is a working entry for the injected
header in the current pack. It is an example of the format, not Codex's
artifact; when Codex publishes a hash-bound one, pass that file instead.

### Rendered view: `--rendered-view DIR`

`DIR` holds one text file per pack source, named exactly the source ID or the
ID plus one extension (`sni-method.txt`). Every quote must then be verbatim
in that file; the pack chunk text is not used for matching. A missing, empty
or ambiguous file fails. Chunk IDs declared beside a quote are not checked in
this mode, because they refer to pack chunks.

For each view file the report gives its sha256, its size next to the pack
size for that source, and how many of its non-blank lines do not occur
verbatim in the pack text. That last number is a warning, not a failure: it
shows whether the view is a cut of the pack or a re-rendering of it.

### Rendered by someone else's function: `--rendered-from-module PATH:FUNC`

This is the mode to use with Codex's preparer, so that this checker and its
validator read the same quotable text:

```
--rendered-from-module scripts/prepare_matched_representations.py:render_source_context
```

The checker imports `PATH`, calls `FUNC` on a deep copy of the loaded pack,
and matches quotes against the result. **This executes the code in `PATH`.**
It is the one place the checker runs code it did not write. No bytecode is
written, and the checker itself still writes no files. `pack` accepts the
same flag and reports only the comparison with the pack.

What the function may return, and what is then checked:

| Result | Matching | Declared `chunk_id` |
|---|---|---|
| `{"chunks": [...]}` or a list of chunk objects (`id`, `source_id`, `text`) | per source, adjacent chunks joined | checked against the rendered chunk |
| `{source_id: text}` | per source | not checked |
| one string | every quote against the whole string | not checked |

With a single string, matching cannot show which source a quote came from.
The report says so (`source_attribution_checked_by_matching: false`) and
warns; only the declared source ID's membership in the pack is checked. I did
not try to split a concatenated string by guessing at its delimiters.

The report block `rendered_from_module` gives the module's sha256, whether
the function mutated its argument (a failure), whether chunk IDs match the
pack's in order (a failure if not), each chunk and source that differs with
the offset and the removed and added text, and, when the function reports a
`rendered_sha256`, a recomputation of it over the canonical JSON of the
returned chunks (a failure on mismatch). A function that raises, or returns
something else, is an input error (exit 2).

## prompts

Each of `--task-only`, `--raw`, `--atoms`, `--distill` is a text file holding
the complete prompt for that condition. Any may be omitted; omitted conditions
are listed and warned about, or failed with `--require-all`.

### Marker convention

Every prompt must contain exactly one task block, delimited by two lines that
contain only the marker (surrounding spaces are tolerated):

```
<<<TASK>>>
...task statement, definition of hold, scoring rule...
<<<END TASK>>>
```

The text between the marker lines must be byte-identical in every condition.
A difference in whitespace alone still fails, and the report says so. The
markers stay in the prompt sent to the model, so they are the same in every
condition and cost nothing.

### Source IDs

- `raw`, `atoms`, `distill` must each contain every pack source ID. An ID
  counts when it appears literally and is not part of a longer token of
  letters, digits, `_` or `-` (`sni-method:chunk:0001` counts for
  `sni-method`; `sni-method-v2` does not).
- They must contain no ID-like token that is not a pack ID. "ID-like" means a
  match of `--id-regex` (repeatable; defaults: `W` plus six or more digits,
  `arxiv:NNNN.NNNNN`, `local:xxx`).
- `task-only` must contain no pack ID, no ID-like token, and no pack source
  title or URL.

For `raw` the report also lists which pack chunks appear verbatim. This is
informational: a raw prompt built from a subset of chunks is not failed, but
the reviewer can see the subset.

### Forbidden patterns

`--forbid-file` holds one Python regex per line, matched case-insensitively
against the whole of every prompt, task block included. Blank lines and `#`
lines are ignored. The default is `forbidden_patterns.txt` beside the script:
the accuracies 0.737, 0.764, 0.785, 0.793 (also `.737` and the percentage
forms 73.7, 76.4, 78.5, 79.3, which I added), and the phrases "hold wins",
"extrapolation fails", "2.7 points", "sync shock". A forbid file with no
patterns fails the check, so the scan cannot silently do nothing.

## prep-prompts

```
parity_check.py prep-prompts PACK.json PROMPTS.json [--plan PLAN.json] [--manifest MANIFEST.json] \
    [--rendered-from-module PATH:FUNC]
```

For the preparation prompts (the ones that ask a model to write atoms or
distillations), which must show the sources and nothing of the downstream
task. `PROMPTS.json` is a JSON object mapping a prompt name to its text. These
prompts carry no task block, so the `prompts` subcommand does not apply.

Each prompt is split at the source marker (default: a blank line, then a
`CANONICAL SOURCES` line; change with `--source-marker`) into instruction
text and source material. The check fails if:

- a forbidden result pattern occurs anywhere in a prompt (`--forbid-file`);
- a task term occurs in the instruction text (`--blind-file`, default
  `task_blind_patterns.txt`: hold, baseline, DSL, Cora, GCN, estimator,
  epoch, seed, candidate, program and similar). The source material is not
  scanned with this list, because the papers use those words themselves;
- with `--plan`, any sentence-sized fragment (30 characters or more) of the
  plan's `task` or `grammar` text occurs anywhere in a prompt;
- a prompt contains a `<<<TASK>>>` marker, lacks a pack source ID, or names
  an ID-like token that is not in the pack;
- the source material is not byte-identical across the prompts;
- with `--rendered-from-module`, a rendered chunk is not present verbatim;
- with `--manifest`, a prompt's sha256 or character count differs from the
  manifest's `prompts` entry.

The report prints each instruction text in full, so the reviewer can read it.

With `--plan`, the plan's own `task` and `grammar` text is also scanned for
forbidden patterns and result-document fragments (`plan_task_text_scan`),
because that text becomes model-facing in the generation prompts.

### Extra leak sources (both `prompts` and `prep-prompts`)

- `--also-forbid FILE` (repeatable): a further pattern file scanned together
  with `--forbid-file`. `forbidden_patterns_stage0.txt` holds the numbers,
  control names and conclusions of the 2026-11-18 development control screen
  and the comparator amendment.
- `--derived-from FILE` (repeatable): a result document. No sentence-sized
  fragment of it (30 characters or more, compared without regard to case or
  whitespace) may occur in any prompt. Use it for findings notes, control
  selections and study READMEs.

## receipt

```
parity_check.py receipt --out RECEIPT.json NAME=REPORT.json [NAME=REPORT.json ...] [--input PATH ...]
```

Each `REPORT.json` is the saved stdout of a `pack`, `atoms` or `prompts` run;
`NAME` is a label of your choice (`pack`, `atoms`, `distillations`,
`prompts`). The receipt holds:

- `checker` and `forbidden_patterns_file`: path, sha256, size;
- per check: `ok`, the exact arguments recorded in the report, the report's
  sha256, failures and warnings, and headline counts;
- `files`: sha256 of every report, of every input file the reports recorded,
  and of any `--input` extras, with the roles each file played;
- overall `ok`, and `created_utc`.

The receipt is `ok` only if every check passed, every recorded input file
still has the sha256 it had when its check ran, and every report was produced
by the same `parity_check.py` that writes the receipt. It is written even
when not `ok` (exit 1), so a failure can be bound too. An existing `--out`
path is never overwritten (exit 2).

Command lines come from the reports, not from what the caller types, so they
cannot be misquoted. They are the argument lists as the checker received
them; shell redirection is not part of them. The receipt does not re-run
any check, and it hashes files, not directories: a rendered-view directory
is bound through the files it contained when the check ran.

## Limits

- **A verbatim quote is not a faithful atom.** The check shows the quote is
  in the source. It says nothing about whether the atom's statement, inputs,
  outputs or assumptions follow from the quote, or whether the quote was
  taken out of context.
- **Paraphrased leakage is invisible.** "The baseline beat both predictors by
  roughly three points" passes. So do "0.74", "seventy-four percent" and any
  result not on the list. The scan catches copy-paste, not knowledge.
- **Source-ID parity is not content parity.** A prompt that names all five
  IDs and then draws 95% of its content from one source passes. The atoms
  per-source counts and coverage give a partial view for atoms; nothing here
  measures a distillation's balance.
- **Foreign-source detection is only as good as `--id-regex`.** A paper
  cited by title, author or bare arXiv number in a source condition is not
  seen. In `task-only`, titles and URLs are checked only as exact strings.
- **Nothing checks blindness.** The checker cannot tell whether atoms or
  distillations were prepared without sight of the task, the DSL or the
  results. That needs the preparation prompts and call logs.
- **Coverage is characters quoted, not information kept.** Low coverage is
  expected; the number is for comparing sources, not for judging quality.
- **Whitespace normalisation is the only tolerance.** Unicode variants
  (ligatures, curly quotes, NFC versus NFD) count as misses. A quote that
  occurs more than once is located at its first occurrence.
- **Character counts are not token counts.** Prompt sizes are reported in
  characters; the LaTeX-heavy source will tokenise worse than prose.
- **The pack is taken as given.** Without `--root` the checker proves only
  that the pack is self-consistent. With it, that the pack matches the local
  files. Neither shows that the files match the published papers.
- **Short quotes match trivially.** They are warned about, not failed.
- **An exclusion only covers what it lists.** The checker verifies that an
  excluded text is in the pack and matches its hash. It cannot tell whether
  the list is complete, or whether a listed span really is non-source text.
  A paraphrase of an excluded header is not caught.
- **This checker is narrower than Codex's validator.** By default it checks
  source IDs, quote spans and declared chunks. Record counts, per-source
  quota, evidence entries per record, repeated chunk IDs and quote length
  are checked only when the flags above are given. The record schema (exact
  keys, field lengths other than quotes) is never checked. A file that
  passes here can still be rejected there.
- **Task blindness is checked by word list and by copied fragments.** An
  instruction that hints at the task in words that are on neither list
  passes. The printed instruction text is short; read it.
- **Result-document fragments are matched as copied text.** A finding
  restated in other words, or a number rounded differently from the listed
  forms, is not caught by `--derived-from` or by the pattern files.
- **A receipt binds, it does not vouch.** It shows which files and which
  checker produced which result. A report edited by hand before the receipt
  is written is hashed as edited.
- **A rendered view is trusted as given.** In that mode the checker shows the
  quote is in the view. Whether the view is the text every condition
  actually saw is for the reviewer to confirm from the prompt files; the
  line-overlap count against the pack is only a hint.
