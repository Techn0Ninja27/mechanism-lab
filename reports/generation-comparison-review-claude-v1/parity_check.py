#!/usr/bin/env python3
"""Read-only parity checker for the generation-comparison pilot.

Subcommands (each prints one JSON report on stdout):

    pack    PACK.json [--root DIR] [--forbid-file FILE] [--exclude-file FILE]
    atoms   PACK.json ATOMS.jsonl|ATOMS.json [--exclude-file F | --rendered-view DIR] ...
    prompts PACK.json [--raw F] [--atoms F] [--distill F] [--task-only F]

Exit codes: 0 = every check passed, 1 = at least one check failed,
2 = the inputs could not be read or the command line was wrong.

    prep-prompts PACK.json PROMPTS.json [--plan PLAN.json] [--manifest MANIFEST.json] ...
    receipt --out RECEIPT.json NAME=REPORT.json [NAME=REPORT.json ...]

Standard library only. Never opens a network connection, never calls a model.
The pack, atoms and prompts checks write no files. `receipt` writes exactly
one new file and refuses to overwrite. See CHECKER.md for conventions and limits.
"""

from __future__ import annotations

import argparse
import copy
import datetime
import hashlib
import importlib.util
import json
import re
import statistics
import sys
from pathlib import Path
from typing import Any, Callable

TASK_START = "<<<TASK>>>"
TASK_END = "<<<END TASK>>>"
CONDITIONS = ("task-only", "raw", "atoms", "distill")
SOURCE_CONDITIONS = ("raw", "atoms", "distill")
DEFAULT_FORBID_FILE = Path(__file__).resolve().parent / "forbidden_patterns.txt"
DEFAULT_BLIND_FILE = Path(__file__).resolve().parent / "task_blind_patterns.txt"
DEFAULT_SOURCE_MARKER = "\n\nCANONICAL SOURCES\n"
# Tokens that look like a source identifier. Used only to spot identifiers
# that are NOT in the pack; pack identifiers are always searched literally.
RECORD_KEYS = ("atoms", "distillations", "records")
DEFAULT_ID_REGEXES = (r"\bW\d{6,}\b", r"\barxiv:\d{4}\.\d{4,5}(?:v\d+)?\b", r"\blocal:[A-Za-z0-9_-]+")
ID_BOUNDARY = r"A-Za-z0-9_\-"


class InputError(Exception):
    """The inputs are unusable (as opposed to a check that ran and failed)."""


# --------------------------------------------------------------------------
# helpers


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def canonical_json(value: Any) -> bytes:
    """Same canonical form as generation/sourcepack.py::_digest."""
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")


def read_text(path: str | Path) -> str:
    try:
        with open(path, "r", encoding="utf-8", newline="") as handle:
            return handle.read()
    except (OSError, UnicodeDecodeError) as exc:
        raise InputError(f"cannot read {path}: {exc}") from exc


def load_pack(path: str | Path) -> tuple[dict[str, Any], bytes]:
    try:
        raw = Path(path).read_bytes()
    except OSError as exc:
        raise InputError(f"cannot read pack {path}: {exc}") from exc
    try:
        pack = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise InputError(f"pack {path} is not valid UTF-8 JSON: {exc}") from exc
    if not isinstance(pack, dict):
        raise InputError("pack must be a JSON object")
    if not isinstance(pack.get("sources"), list) or not isinstance(pack.get("chunks"), list):
        raise InputError("pack must contain 'sources' and 'chunks' lists")
    for source in pack["sources"]:
        if not isinstance(source, dict) or not isinstance(source.get("id"), str):
            raise InputError("every pack source must be an object with a string 'id'")
    for chunk in pack["chunks"]:
        if not isinstance(chunk, dict) or not isinstance(chunk.get("text"), str):
            raise InputError("every pack chunk must be an object with a string 'text'")
    return pack, raw


def normalise_ws(text: str) -> tuple[str, list[int]]:
    """Collapse whitespace runs to one space and strip the ends.

    Returns the normalised string and, for each normalised character, the
    offset of the original character it came from.
    """
    out: list[str] = []
    index: list[int] = []
    pending: int | None = None
    for position, char in enumerate(text):
        if char.isspace():
            if out and pending is None:
                pending = position
            continue
        if pending is not None:
            out.append(" ")
            index.append(pending)
            pending = None
        out.append(char)
        index.append(position)
    return "".join(out), index


class Segment:
    """A contiguous run of pack text for one source.

    Adjacent chunks (end_line + 1 == next start_line) are joined with a
    newline, which is how the packer split them. Chunks separated by omitted
    lines are kept apart so a quote cannot match across a gap.
    """

    def __init__(self, chunk: dict[str, Any]):
        self.text = chunk["text"]
        self.chunk_ids = [chunk.get("id")]
        self.chunk_starts = [0]
        self.end_line = chunk.get("end_line")
        self._norm: tuple[str, list[int]] | None = None

    def extend(self, chunk: dict[str, Any]) -> None:
        self.chunk_starts.append(len(self.text) + 1)
        self.text = self.text + "\n" + chunk["text"]
        self.chunk_ids.append(chunk.get("id"))
        self.end_line = chunk.get("end_line")

    @property
    def norm(self) -> tuple[str, list[int]]:
        if self._norm is None:
            self._norm = normalise_ws(self.text)
        return self._norm

    def chunk_at(self, offset: int) -> Any:
        found = self.chunk_ids[0]
        for chunk_id, start in zip(self.chunk_ids, self.chunk_starts):
            if start <= offset:
                found = chunk_id
        return found


def build_segments(pack: dict[str, Any]) -> dict[str, list[Segment]]:
    segments: dict[str, list[Segment]] = {source["id"]: [] for source in pack["sources"]}
    for chunk in pack["chunks"]:
        sid = chunk.get("source_id")
        if sid not in segments:
            continue
        runs = segments[sid]
        start = chunk.get("start_line")
        if runs and isinstance(start, int) and isinstance(runs[-1].end_line, int) and start == runs[-1].end_line + 1:
            runs[-1].extend(chunk)
        else:
            runs.append(Segment(chunk))
    return segments


Span = tuple[int, int, int]  # (start, end, exclusion index) in segment coordinates


def _occurrences(haystack: str, needle: str, lo: int = 0, hi: int | None = None) -> list[int]:
    found: list[int] = []
    position = haystack.find(needle, lo, hi)
    while position >= 0:
        found.append(position)
        position = haystack.find(needle, position + 1, hi)
    return found


def find_quote(segments: list[Segment], quote: str,
               blocked: list[list[Span]] | None = None) -> dict[str, Any] | None:
    """Locate a quote: exact occurrences first, then whitespace-normalised ones.

    Without ``blocked`` this is the first occurrence. With ``blocked`` (excluded
    spans per segment) the first occurrence that overlaps no excluded span is
    returned; if every occurrence overlaps one, the first is returned with
    ``excluded_by`` listing the exclusion indices it overlaps. A quote whose
    verbatim occurrences are all excluded is not retried in normalised form.
    """
    first_blocked: dict[str, Any] | None = None

    def consider(status: str, number: int, start: int, end: int) -> dict[str, Any] | None:
        nonlocal first_blocked
        result = {"status": status, "segment": number, "start": start, "end": end,
                  "chunk_id": segments[number].chunk_at(start)}
        hits = sorted({index for lo, hi, index in (blocked[number] if blocked else []) if start < hi and lo < end})
        if not hits:
            return result
        if first_blocked is None:
            result["excluded_by"] = hits
            first_blocked = result
        return None

    for number, segment in enumerate(segments):
        for offset in _occurrences(segment.text, quote):
            result = consider("exact", number, offset, offset + len(quote))
            if result is not None:
                return result
    if first_blocked is not None:
        # The quote occurs verbatim, only inside excluded text. Do not let
        # whitespace normalisation (which drops leading and trailing
        # whitespace) relocate it to a neighbouring span.
        return first_blocked
    norm_quote, _ = normalise_ws(quote)
    if not norm_quote:
        return None
    for number, segment in enumerate(segments):
        norm_text, index = segment.norm
        for offset in _occurrences(norm_text, norm_quote):
            result = consider("whitespace_normalised", number, index[offset],
                              index[offset + len(norm_quote) - 1] + 1)
            if result is not None:
                return result
    return first_blocked


def chunk_locations(segments: dict[str, list[Segment]]) -> dict[Any, tuple[str, int, int, int]]:
    """chunk id -> (source id, segment number, start, end) in segment coordinates."""
    where: dict[Any, tuple[str, int, int, int]] = {}
    for sid, runs in segments.items():
        for number, segment in enumerate(runs):
            starts = segment.chunk_starts
            for i, chunk_id in enumerate(segment.chunk_ids):
                end = starts[i + 1] - 1 if i + 1 < len(starts) else len(segment.text)
                where[chunk_id] = (sid, number, starts[i], end)
    return where


def load_exclusions(path: str | Path, segments: dict[str, list[Segment]]
                    ) -> tuple[list[dict[str, Any]], dict[str, list[list[Span]]], list[str], list[str]]:
    """Read and verify a non-quotable-span file.

    The file is a JSON list (or an object with an ``exclusions`` list) of
    objects with ``chunk_id`` and/or ``source_id``, ``text`` and ``sha256``
    (of the UTF-8 text). An entry is applied only if its hash matches and its
    text occurs in the named chunk or source; every occurrence there is
    excluded. Returns (report rows, spans per source per segment, failures,
    warnings).
    """
    try:
        data = json.loads(read_text(path))
    except ValueError as exc:
        raise InputError(f"exclude file {path} is not valid JSON: {exc}") from exc
    if isinstance(data, dict) and isinstance(data.get("exclusions"), list):
        data = data["exclusions"]
    if not isinstance(data, list):
        raise InputError(f"exclude file {path} must be a JSON list (or an object with an 'exclusions' list)")
    where = chunk_locations(segments)
    spans: dict[str, list[list[Span]]] = {sid: [[] for _ in runs] for sid, runs in segments.items()}
    rows: list[dict[str, Any]] = []
    failures: list[str] = []
    warnings: list[str] = []
    if not data:
        warnings.append(f"exclude file {path} contains no exclusions")
    for index, entry in enumerate(data):
        row: dict[str, Any] = {"index": index, "applied": False}
        rows.append(row)

        def reject(reason: str) -> None:
            row["error"] = reason
            failures.append(f"exclusion {index}: {reason}")

        if not isinstance(entry, dict):
            reject("entry is not a JSON object")
            continue
        chunk_id, sid, text, digest = entry.get("chunk_id"), entry.get("source_id"), entry.get("text"), entry.get("sha256")
        row.update(chunk_id=chunk_id, source_id=sid)
        if not isinstance(text, str) or not text:
            reject("'text' is missing or empty")
            continue
        actual = sha256_text(text)
        row.update(text_chars=len(text), text_head=text[:80], sha256_recorded=digest, sha256_actual=actual,
                   sha256_matches=digest == actual)
        if digest != actual:
            reject(f"sha256 does not match the text (recorded {digest!r}, actual {actual})")
            continue
        if chunk_id is not None:
            if chunk_id not in where:
                reject(f"chunk_id {chunk_id!r} is not in the matched text")
                continue
            owner, number, lo, hi = where[chunk_id]
            if sid is not None and sid != owner:
                reject(f"chunk_id {chunk_id!r} belongs to source {owner!r}, not {sid!r}")
                continue
            scopes = [(owner, number, lo, hi)]
        elif sid is not None:
            if sid not in segments:
                reject(f"source_id {sid!r} is not in the matched text")
                continue
            scopes = [(sid, number, 0, len(segment.text)) for number, segment in enumerate(segments[sid])]
        else:
            reject("entry names neither chunk_id nor source_id")
            continue
        occurrences = []
        for owner, number, lo, hi in scopes:
            segment = segments[owner][number]
            for start in _occurrences(segment.text, text, lo, hi):
                spans[owner][number].append((start, start + len(text), index))
                occurrences.append({"source_id": owner, "chunk_id": segment.chunk_at(start),
                                    "start": start, "end": start + len(text)})
        if not occurrences:
            reject(f"text does not occur in {'chunk ' + repr(chunk_id) if chunk_id is not None else 'source ' + repr(sid)}")
            continue
        row.update(applied=True, occurrences=occurrences)
        if len(occurrences) > 1:
            warnings.append(f"exclusion {index}: text occurs {len(occurrences)} times in its scope; all are excluded")
    return rows, spans, failures, warnings


def quotable_counts(segments: dict[str, list[Segment]],
                    spans: dict[str, list[list[Span]]]) -> dict[str, dict[str, int]]:
    """Per source: characters of text, characters excluded, characters quotable.

    Newlines that only join adjacent chunks are not counted on either side.
    """
    counts: dict[str, dict[str, int]] = {}
    for sid, runs in segments.items():
        chars = excluded = 0
        for number, segment in enumerate(runs):
            mask = bytearray(len(segment.text))
            for start, end, _ in spans.get(sid, [[] for _ in runs])[number]:
                mask[start:end] = b"\x01" * (end - start)
            joins = [start - 1 for start in segment.chunk_starts[1:]]
            for join in joins:
                mask[join] = 0
            chars += len(segment.text) - len(joins)
            excluded += sum(mask)
        counts[sid] = {"chars": chars, "excluded_chars": excluded, "quotable_chars": chars - excluded}
    return counts


def exclusion_report(path: str | Path, segments: dict[str, list[Segment]], failures: list[str],
                     warnings: list[str]) -> tuple[dict[str, Any], dict[str, list[list[Span]]]]:
    rows, spans, bad, notes = load_exclusions(path, segments)
    failures.extend(bad)
    warnings.extend(notes)
    per_source = quotable_counts(segments, spans)
    total = sum(row["quotable_chars"] for row in per_source.values())
    return {
        "file": str(path), "file_sha256": hashlib.sha256(Path(path).read_bytes()).hexdigest(),
        "entry_count": len(rows), "applied_count": sum(1 for row in rows if row["applied"]),
        "entries": rows, "per_source": per_source,
        "total_chars": sum(row["chars"] for row in per_source.values()),
        "total_excluded_chars": sum(row["excluded_chars"] for row in per_source.values()),
        "total_quotable_chars": total,
        "share_of_quotable": {sid: round(row["quotable_chars"] / total, 4) if total else 0.0
                              for sid, row in per_source.items()},
    }, spans


def load_rendered_view(directory: str | Path, pack_ids: list[str], pack_segments: dict[str, list[Segment]]
                       ) -> tuple[dict[str, list[Segment]], dict[str, Any], list[str], list[str]]:
    """One text file per source id: named exactly the id, or the id plus an extension."""
    root = Path(directory)
    if not root.is_dir():
        raise InputError(f"rendered view {directory} is not a directory")
    files = sorted(p for p in root.iterdir() if p.is_file() and not p.name.startswith("."))
    segments: dict[str, list[Segment]] = {}
    info: dict[str, Any] = {}
    failures: list[str] = []
    warnings: list[str] = []
    used: set[Path] = set()
    for sid in pack_ids:
        matches = [p for p in files if p.name == sid or p.stem == sid]
        segments[sid] = []
        if len(matches) != 1:
            reason = "no file" if not matches else f"{len(matches)} files ({[p.name for p in matches]})"
            failures.append(f"rendered view: {reason} for source {sid!r}")
            info[sid] = {"file": None, "error": reason}
            continue
        used.add(matches[0])
        text = read_text(matches[0])
        if not text.strip():
            failures.append(f"rendered view: file for source {sid!r} is empty")
        else:
            segments[sid] = [Segment({"text": text, "id": f"rendered-view:{matches[0].name}"})]
        lines = [line for line in text.splitlines() if line.strip()]
        absent = [line for line in lines if not any(line in seg.text for seg in pack_segments.get(sid, []))]
        info[sid] = {"file": matches[0].name, "chars": len(text), "sha256": sha256_text(text),
                     "pack_chars": sum(len(seg.text) for seg in pack_segments.get(sid, [])),
                     "nonblank_lines": len(lines), "nonblank_lines_not_verbatim_in_pack_text": len(absent)}
        if absent:
            warnings.append(f"rendered view for {sid!r}: {len(absent)} of {len(lines)} non-blank line(s) "
                            "do not occur verbatim in the pack text for that source")
    extra = [p.name for p in files if p not in used]
    if extra:
        warnings.append(f"rendered view: file(s) matching no pack source id: {extra}")
    return segments, info, failures, warnings


def load_render_function(spec: str) -> Callable[[Any], Any]:
    """Import ``PATH:FUNC``. This EXECUTES the code in PATH (no bytecode is written)."""
    path_text, _, name = spec.rpartition(":")
    if not path_text or not name:
        raise InputError(f"--rendered-from-module expects PATH:FUNC, got {spec!r}")
    path = Path(path_text).resolve()
    if not path.is_file():
        raise InputError(f"render module {path} is not a file")
    sys.dont_write_bytecode = True
    module_name = "_parity_render_" + hashlib.sha256(str(path).encode()).hexdigest()[:12]
    try:
        module_spec = importlib.util.spec_from_file_location(module_name, path)
        if module_spec is None or module_spec.loader is None:
            raise ImportError("no import spec")
        module = importlib.util.module_from_spec(module_spec)
        sys.modules[module_name] = module
        module_spec.loader.exec_module(module)
    except Exception as exc:  # the module is someone else's code; report, do not crash
        raise InputError(f"cannot import render module {path}: {type(exc).__name__}: {exc}") from exc
    function = getattr(module, name, None)
    if not callable(function):
        raise InputError(f"{path} has no callable {name!r}")
    return function


def edit_region(old: str, new: str) -> dict[str, Any]:
    """Smallest single replacement turning old into new (common prefix and suffix trimmed)."""
    prefix = 0
    limit = min(len(old), len(new))
    while prefix < limit and old[prefix] == new[prefix]:
        prefix += 1
    suffix = 0
    while suffix < limit - prefix and old[len(old) - 1 - suffix] == new[len(new) - 1 - suffix]:
        suffix += 1
    removed, added = old[prefix:len(old) - suffix], new[prefix:len(new) - suffix]
    return {"offset": prefix, "removed_chars": len(removed), "added_chars": len(added),
            "removed_text": removed[:300], "added_text": added[:300],
            "removed_sha256": sha256_text(removed), "pure_deletion": not added}


def render_with_module(spec: str, pack: dict[str, Any], pack_segments: dict[str, list[Segment]]
                       ) -> tuple[dict[str, list[Segment]], list[dict[str, Any]] | None, dict[str, Any],
                                  list[str], list[str]]:
    """Call the render function on a copy of the pack and turn its result into segments.

    Accepted results: {"chunks": [...]} or a bare list of chunk objects (id,
    source_id, text); a {source_id: text} mapping; or one string. Returns
    (segments, rendered chunks or None, report, failures, warnings).
    """
    function = load_render_function(spec)
    before = canonical_json(pack)
    argument = copy.deepcopy(pack)
    try:
        result = function(argument)
    except Exception as exc:
        raise InputError(f"render function raised {type(exc).__name__}: {exc}") from exc
    failures: list[str] = []
    warnings: list[str] = []
    pack_ids = [source["id"] for source in pack["sources"]]
    module_path = Path(spec.rpartition(":")[0]).resolve()
    info: dict[str, Any] = {"module": str(module_path), "function": spec.rpartition(":")[2],
                            "module_sha256": hashlib.sha256(module_path.read_bytes()).hexdigest(),
                            "pack_argument_mutated": canonical_json(argument) != before}
    if info["pack_argument_mutated"]:
        failures.append("render function mutated the pack it was given")

    def pack_text(sid: str) -> str:
        return "\n".join(segment.text for segment in pack_segments.get(sid, []))

    chunks = result.get("chunks") if isinstance(result, dict) else result
    if isinstance(chunks, list):
        info["shape"] = "chunks"
        for chunk in chunks:
            if not isinstance(chunk, dict) or not isinstance(chunk.get("text"), str):
                raise InputError("render function returned a chunk without string 'text'")
            if chunk.get("source_id") not in pack_ids:
                failures.append(f"rendered chunk {chunk.get('id')!r} names unknown source {chunk.get('source_id')!r}")
        original = {chunk.get("id"): chunk for chunk in pack["chunks"]}
        rendered_ids = [chunk.get("id") for chunk in chunks]
        pack_chunk_ids = [chunk.get("id") for chunk in pack["chunks"]]
        info["chunk_ids_identical_and_in_order"] = rendered_ids == pack_chunk_ids
        if rendered_ids != pack_chunk_ids:
            failures.append("rendered chunk ids differ from the pack's (added, dropped or reordered): "
                            f"only in pack {[i for i in pack_chunk_ids if i not in rendered_ids]}, "
                            f"only in rendered {[i for i in rendered_ids if i not in original]}")
        differences = []
        for chunk in chunks:
            base = original.get(chunk.get("id"))
            if base is None:
                continue
            changed_fields = sorted(k for k in set(base) | set(chunk) if k != "text" and base.get(k) != chunk.get(k))
            if base["text"] != chunk["text"] or changed_fields:
                row = {"chunk_id": chunk.get("id"), "source_id": chunk.get("source_id"),
                       "pack_chars": len(base["text"]), "rendered_chars": len(chunk["text"]),
                       "other_fields_changed": changed_fields}
                row.update(edit_region(base["text"], chunk["text"]))
                differences.append(row)
                if not row["pure_deletion"]:
                    warnings.append(f"rendered chunk {chunk.get('id')!r} adds or rewrites text, not only deletes it")
        info["chunk_differences"] = differences
        if isinstance(result, dict) and "rendered_sha256" in result:
            recomputed = hashlib.sha256(canonical_json(chunks)).hexdigest()
            info["rendered_sha256_reported"] = result["rendered_sha256"]
            info["rendered_sha256_recomputed"] = recomputed
            info["rendered_sha256_matches"] = recomputed == result["rendered_sha256"]
            if not info["rendered_sha256_matches"]:
                failures.append("rendered_sha256 reported by the function does not match the chunks it returned")
        if isinstance(result, dict) and "exclusions" in result:
            info["exclusions_reported_by_function"] = result["exclusions"]
        segments = build_segments({"sources": pack["sources"], "chunks": chunks})
        rendered_chunks: list[dict[str, Any]] | None = chunks
    elif isinstance(result, dict) and all(isinstance(v, str) for v in result.values()):
        info["shape"] = "per_source"
        rendered_chunks = None
        segments = {sid: [] for sid in pack_ids}
        for sid in pack_ids:
            if sid not in result:
                failures.append(f"render function returned no text for source {sid!r}")
            elif result[sid].strip():
                segments[sid] = [Segment({"text": result[sid], "id": f"rendered:{sid}"})]
        extra = [key for key in result if key not in pack_ids]
        if extra:
            failures.append(f"render function returned text for unknown source(s) {extra}")
    elif isinstance(result, str):
        info["shape"] = "single_string"
        info["source_attribution_checked_by_matching"] = False
        rendered_chunks = None
        segments = {sid: [Segment({"text": result, "id": "rendered:whole-string"})] for sid in pack_ids}
        verbatim = [chunk.get("id") for chunk in pack["chunks"] if chunk["text"] in result]
        info["chars"] = len(result)
        info["sha256"] = sha256_text(result)
        info["pack_chunks_verbatim_in_string"] = len(verbatim)
        info["pack_chunks_not_verbatim_in_string"] = [c.get("id") for c in pack["chunks"] if c.get("id") not in verbatim]
        warnings.append("render function returned one string: each quote is matched against the whole string, so "
                        "matching does not show which source a quote came from; only the declared source id is "
                        "checked for membership in the pack, and per-source coverage is not meaningful")
    else:
        raise InputError(f"render function returned an unsupported {type(result).__name__}; expected "
                         "{'chunks': [...]}, a list of chunks, a {source_id: text} mapping, or a string")
    if info["shape"] != "single_string":
        per_source = {}
        for sid in pack_ids:
            old, new = pack_text(sid), "\n".join(segment.text for segment in segments.get(sid, []))
            row = {"pack_chars": len(old), "rendered_chars": len(new), "identical": old == new}
            if old != new:
                row.update(edit_region(old, new))
            per_source[sid] = row
        info["per_source"] = per_source
        info["total_rendered_chars"] = sum(row["rendered_chars"] for row in per_source.values())
    return segments, rendered_chunks, info, failures, warnings


def load_patterns(path: str | Path) -> list[tuple[str, re.Pattern[str]]]:
    """One case-insensitive regex per line; blank lines and '#' lines ignored."""
    patterns: list[tuple[str, re.Pattern[str]]] = []
    for number, line in enumerate(read_text(path).splitlines(), 1):
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        try:
            patterns.append((line, re.compile(line, re.IGNORECASE)))
        except re.error as exc:
            raise InputError(f"{path}:{number}: invalid regex {line!r}: {exc}") from exc
    return patterns


def scan_forbidden(text: str, patterns: list[tuple[str, re.Pattern[str]]]) -> list[dict[str, Any]]:
    hits = []
    for source, pattern in patterns:
        for match in pattern.finditer(text):
            lo, hi = max(0, match.start() - 40), min(len(text), match.end() + 40)
            hits.append({"pattern": source, "match": match.group(0),
                         "line": text.count("\n", 0, match.start()) + 1,
                         "offset": match.start(), "context": text[lo:hi]})
    return hits


def id_occurs(text: str, source_id: str) -> bool:
    """Literal occurrence not embedded in a longer identifier-like token."""
    pattern = rf"(?<![{ID_BOUNDARY}]){re.escape(source_id)}(?![{ID_BOUNDARY}])"
    return re.search(pattern, text) is not None


RUN: dict[str, Any] = {"argv": [], "inputs": []}


def file_entry(path: str | Path) -> dict[str, Any]:
    resolved = Path(path).resolve()
    try:
        data = resolved.read_bytes()
    except OSError as exc:
        raise InputError(f"cannot read {path}: {exc}") from exc
    return {"path": str(resolved), "sha256": hashlib.sha256(data).hexdigest(), "bytes": len(data)}


def note_input(role: str, path: str | Path | None) -> None:
    """Record a file this run reads, so a receipt can bind the report to it."""
    if path:
        RUN["inputs"].append(dict(file_entry(path), role=role))


def finish(report: dict[str, Any]) -> int:
    report["ok"] = not report["failures"]
    ordered = {"check": report.pop("check"), "ok": report.pop("ok"),
               "failures": report.pop("failures"), "warnings": report.pop("warnings"),
               "argv": ["parity_check.py", *RUN["argv"]], "checker": file_entry(__file__),
               "inputs": list(RUN["inputs"])}
    ordered.update(report)
    json.dump(ordered, sys.stdout, indent=2, ensure_ascii=False)
    sys.stdout.write("\n")
    return 0 if ordered["ok"] else 1


# --------------------------------------------------------------------------
# pack


def pack_summary(pack: dict[str, Any], raw: bytes, root: str | None,
                 patterns: list[tuple[str, re.Pattern[str]]] | None,
                 exclude_file: str | None = None, render_spec: str | None = None) -> dict[str, Any]:
    failures: list[str] = []
    warnings: list[str] = []
    sources, chunks = pack["sources"], pack["chunks"]

    ids = [source["id"] for source in sources]
    for duplicate in sorted({i for i in ids if ids.count(i) > 1}):
        failures.append(f"duplicate source id {duplicate!r}")
    chunk_ids = [chunk.get("id") for chunk in chunks]
    for duplicate in sorted({str(i) for i in chunk_ids if chunk_ids.count(i) > 1}):
        failures.append(f"duplicate chunk id {duplicate!r}")

    by_source: dict[str, list[dict[str, Any]]] = {i: [] for i in ids}
    chunk_rows = []
    for position, chunk in enumerate(chunks):
        sid = chunk.get("source_id")
        if sid not in by_source:
            failures.append(f"chunk {chunk.get('id', position)!r} names unknown source {sid!r}")
        else:
            by_source[sid].append(chunk)
        chunk_rows.append({"id": chunk.get("id"), "source_id": sid, "chars": len(chunk["text"]),
                           "start_line": chunk.get("start_line"), "end_line": chunk.get("end_line"),
                           "text_sha256": sha256_text(chunk["text"])})

    total = sum(len(chunk["text"]) for chunk in chunks)
    limits = pack.get("limits") if isinstance(pack.get("limits"), dict) else None
    chunk_limit = limits.get("chunk_chars") if limits else None
    segments = build_segments(pack)
    levels: dict[str, list[str]] = {}
    source_rows = []
    for source in sources:
        sid = source["id"]
        own = by_source.get(sid, [])
        chars = sum(len(chunk["text"]) for chunk in own)
        row: dict[str, Any] = {
            "id": sid, "title": source.get("title"),
            "evidence_level": source.get("evidence_level", "not recorded"),
            "chunk_chars": chars, "share_of_pack": round(chars / total, 4) if total else 0.0,
            "chunks": len(own), "contiguous_segments": len(segments.get(sid, [])),
            "recorded_content_chars": source.get("content_chars"),
            "recorded_included_chars": source.get("included_chars"),
            "recorded_chunk_count": source.get("chunk_count"),
            "recorded_total_chunk_count": source.get("total_chunk_count"),
            "truncated": source.get("truncated"), "omitted_chunks": source.get("omitted_chunks"),
            "content_sha256": source.get("content_sha256"),
        }
        levels.setdefault(str(row["evidence_level"]), []).append(sid)
        if not own:
            failures.append(f"source {sid!r} has no chunks")
        if isinstance(source.get("included_chars"), int) and source["included_chars"] != chars:
            failures.append(f"source {sid!r}: recorded included_chars {source['included_chars']} != chunk text {chars}")
        if isinstance(source.get("chunk_count"), int) and source["chunk_count"] != len(own):
            failures.append(f"source {sid!r}: recorded chunk_count {source['chunk_count']} != {len(own)} chunks")
        for chunk in own:
            recorded = chunk.get("source_sha256")
            if recorded is not None and source.get("content_sha256") is not None and recorded != source["content_sha256"]:
                failures.append(f"chunk {chunk.get('id')!r}: source_sha256 differs from source content_sha256")
            if isinstance(chunk_limit, int) and len(chunk["text"]) > chunk_limit:
                warnings.append(f"chunk {chunk.get('id')!r} has {len(chunk['text'])} chars, over chunk_chars {chunk_limit}")
        if source.get("truncated") or (source.get("omitted_chunks") or 0) > 0:
            warnings.append(f"source {sid!r} is truncated in the pack (omitted_chunks={source.get('omitted_chunks')})")
        if len(segments.get(sid, [])) > 1:
            warnings.append(f"source {sid!r} has non-adjacent chunks; quotes cannot match across the gaps")
        if root is not None and isinstance(source.get("path"), str):
            path = Path(root) / source["path"]
            try:
                data = path.read_bytes()
            except OSError as exc:
                failures.append(f"source {sid!r}: cannot read {path}: {exc}")
            else:
                row["file_sha256"] = hashlib.sha256(data).hexdigest()
                row["file_sha256_matches_recorded"] = row["file_sha256"] == source.get("content_sha256")
                if not row["file_sha256_matches_recorded"]:
                    failures.append(f"source {sid!r}: file on disk does not match recorded content_sha256")
                joined = "\n".join(chunk["text"] for chunk in own)
                text = data.decode("utf-8", errors="replace")
                row["chunks_reconstruct_file"] = joined in (text, text.rstrip("\n"), "\n".join(text.splitlines()))
        source_rows.append(row)

    if limits:
        if isinstance(limits.get("included_chars"), int) and limits["included_chars"] != total:
            failures.append(f"limits.included_chars {limits['included_chars']} != total chunk text {total}")
        if (limits.get("truncated_source_count") or 0) > 0:
            warnings.append(f"limits.truncated_source_count = {limits['truncated_source_count']}")
        if isinstance(limits.get("max_total_chars"), int) and total > limits["max_total_chars"]:
            failures.append(f"total chunk text {total} exceeds max_total_chars {limits['max_total_chars']}")

    body_digest = hashlib.sha256(canonical_json({k: v for k, v in pack.items() if k != "digest"})).hexdigest()
    if "digest" not in pack:
        warnings.append("pack records no digest")
    elif pack["digest"] != body_digest:
        failures.append("recorded digest does not match the recomputed digest of the pack body")

    if source_rows and total:
        largest = max(source_rows, key=lambda row: row["chunk_chars"])
        if largest["share_of_pack"] > 0.5:
            warnings.append(f"source {largest['id']!r} is {largest['share_of_pack']:.1%} of all pack characters")
    if "evidence_level" not in (sources[0] if sources else {}):
        warnings.append("pack does not record evidence_level; abstract-only status unknown")

    report: dict[str, Any] = {
        "check": "pack", "failures": failures, "warnings": warnings,
        "schema_version": pack.get("schema_version"),
        "source_count": len(sources), "chunk_count": len(chunks), "total_chunk_chars": total,
        "limits": limits,
        "sources_by_evidence_level": levels,
        "abstract_only_sources": levels.get("abstract", []),
        "full_text_sources": levels.get("full_text", []),
        "chars_by_evidence_level": {
            level: sum(row["chunk_chars"] for row in source_rows if str(row["evidence_level"]) == level)
            for level in levels},
        "recorded_digest": pack.get("digest"), "recomputed_body_digest": body_digest,
        "digest_matches": pack.get("digest") == body_digest if "digest" in pack else None,
        "canonical_pack_sha256": hashlib.sha256(canonical_json(pack)).hexdigest(),
        "file_sha256": hashlib.sha256(raw).hexdigest(),
        "sources": source_rows, "chunks": chunk_rows,
    }
    if patterns is not None:
        hits = []
        for chunk in chunks:
            for hit in scan_forbidden(chunk["text"], patterns):
                hit["chunk_id"] = chunk.get("id")
                hits.append(hit)
        report["forbidden_pattern_hits_in_pack_text"] = hits
        if hits:
            warnings.append(f"{len(hits)} forbidden-pattern hit(s) inside the pack text itself; "
                            "a prompt that quotes those passages will fail the prompts check")
    if exclude_file is not None:
        report["exclusions"], _ = exclusion_report(exclude_file, segments, failures, warnings)
    if render_spec is not None:
        _, _, report["rendered"], bad, notes = render_with_module(render_spec, pack, segments)
        failures.extend(bad)
        warnings.extend(notes)
    return report


def cmd_pack(args: argparse.Namespace) -> int:
    pack, raw = load_pack(args.pack)
    patterns = None
    forbid = args.forbid_file or (DEFAULT_FORBID_FILE if DEFAULT_FORBID_FILE.is_file() else None)
    note_input("pack", args.pack)
    note_input("forbid_file", forbid)
    note_input("exclude_file", args.exclude_file)
    if args.rendered_from_module:
        note_input("render_module", args.rendered_from_module.rpartition(":")[0])
    if forbid is not None:
        patterns = load_patterns(forbid)
    return finish(pack_summary(pack, raw, args.root, patterns, args.exclude_file, args.rendered_from_module))


# --------------------------------------------------------------------------
# atoms


def load_records(path: str | Path, records_key: str | None) -> list[tuple[str, Any]]:
    """Read atom records as (label, value) pairs.

    Accepts JSONL (one object per line), a JSON list, or a JSON object holding
    the list under ``records_key`` (default: the first of RECORD_KEYS present).
    A JSONL line that does not parse is returned as a ValueError so it can be
    counted as malformed rather than aborting the run.
    """
    text = read_text(path)
    try:
        whole = json.loads(text)
    except ValueError:
        whole = None
    if isinstance(whole, list):
        return [(f"item {i}", row) for i, row in enumerate(whole)]
    if isinstance(whole, dict):
        keys = [records_key] if records_key else [k for k in RECORD_KEYS if isinstance(whole.get(k), list)]
        if keys and isinstance(whole.get(keys[0]), list):
            return [(f"{keys[0]}[{i}]", row) for i, row in enumerate(whole[keys[0]])]
        if records_key:
            raise InputError(f"{path}: no list under key {records_key!r}")
        return [("line 1", whole)]
    records: list[tuple[str, Any]] = []
    for number, line in enumerate(text.splitlines(), 1):
        if not line.strip():
            continue
        try:
            records.append((f"line {number}", json.loads(line)))
        except ValueError as exc:
            records.append((f"line {number}", exc))
    return records


def collect_quotes(atom: dict[str, Any], path: str, chunk_key: str) -> list[tuple[Any, Any]] | None:
    """Follow a dotted path, fanning out over lists. None if the path is absent.

    Returns (quote, declared_chunk_id) pairs; the chunk id is read from the
    object that directly holds the quote, if it has ``chunk_key``.
    """
    parts = path.split(".")
    parents: list[Any] = [atom]
    for part in parts[:-1]:
        step: list[Any] = []
        for parent in parents:
            value = parent.get(part) if isinstance(parent, dict) else None
            step.extend(value if isinstance(value, list) else [value])
        parents = [value for value in step if isinstance(value, dict)]
    found: list[tuple[Any, Any]] = []
    present = False
    for parent in parents:
        if parts[-1] not in parent:
            continue
        present = True
        value = parent[parts[-1]]
        declared = parent.get(chunk_key) if chunk_key else None
        for quote in (value if isinstance(value, list) else [value]):
            found.append((quote, declared))
    return found if present else None


def parse_quota(spec: str, pack_ids: list[str]) -> dict[str, int | None]:
    """'sni-method=4,*=2' -> expected records per pack source (None = not checked)."""
    explicit: dict[str, int] = {}
    default: int | None = None
    for part in spec.split(","):
        name, separator, value = part.strip().rpartition("=")
        if not separator or not name or not value.strip().isdigit():
            raise InputError(f"--expect-per-source: cannot read {part!r}; expected ID=N or *=N")
        if name == "*":
            default = int(value)
        elif name not in pack_ids:
            raise InputError(f"--expect-per-source names {name!r}, which is not a pack source id")
        else:
            explicit[name] = int(value)
    return {sid: explicit.get(sid, default) for sid in pack_ids}


RANK = {"exact": 0, "whitespace_normalised": 1, "miss": 2, "excluded_overlap": 3, "empty_quote": 4}


def cmd_atoms(args: argparse.Namespace) -> int:
    pack, _ = load_pack(args.pack)
    pack_ids: list[str] = [source["id"] for source in pack["sources"]]
    failures: list[str] = []
    warnings: list[str] = []
    note_input("pack", args.pack)
    note_input("records", args.atoms)
    note_input("exclude_file", args.exclude_file)
    if args.rendered_from_module:
        note_input("render_module", args.rendered_from_module.rpartition(":")[0])
    if args.rendered_view and Path(args.rendered_view).is_dir():
        for view_file in sorted(Path(args.rendered_view).iterdir()):
            if view_file.is_file() and not view_file.name.startswith("."):
                note_input("rendered_view_file", view_file)
    if (args.expect_largest is None) != (args.expect_others is None):
        raise InputError("--expect-largest and --expect-others must be given together")
    if args.expect_largest is not None and args.expect_per_source:
        raise InputError("--expect-per-source and --expect-largest/--expect-others are alternatives")
    explicit_quota = parse_quota(args.expect_per_source, pack_ids) if args.expect_per_source else None
    pack_segments = build_segments(pack)
    view_info: dict[str, Any] | None = None
    module_info: dict[str, Any] | None = None
    match_chunks: list[dict[str, Any]] = pack["chunks"]
    check_declared = True
    if args.rendered_from_module:
        mode = "rendered_from_module"
        segments, rendered_chunks, module_info, bad, notes = render_with_module(
            args.rendered_from_module, pack, pack_segments)
        failures.extend(bad)
        warnings.extend(notes)
        if rendered_chunks is not None:
            match_chunks = rendered_chunks
        else:
            check_declared = False
    elif args.rendered_view:
        check_declared = False
        mode = "rendered_view"
        segments, view_info, bad, notes = load_rendered_view(args.rendered_view, pack_ids, pack_segments)
        failures.extend(bad)
        warnings.extend(notes)
    else:
        mode = "pack_chunks"
        segments = pack_segments
    exclusions: dict[str, Any] | None = None
    blocked: dict[str, list[list[Span]]] | None = None
    if args.exclude_file:
        exclusions, blocked = exclusion_report(args.exclude_file, segments, failures, warnings)
    violations: list[dict[str, Any]] = []
    chunk_text = {chunk.get("id"): chunk["text"] for chunk in match_chunks}
    chunk_source = {chunk.get("id"): chunk.get("source_id") for chunk in match_chunks}
    hashes = {source["id"]: source.get("content_sha256") for source in pack["sources"]}
    masks = {sid: [bytearray(len(seg.text)) for seg in segments[sid]] for sid in pack_ids}
    exact_masks = {sid: [bytearray(len(seg.text)) for seg in segments[sid]] for sid in pack_ids}
    quote_paths = [path.strip() for path in args.quote_field.split(",") if path.strip()]

    rows: list[dict[str, Any]] = []
    counts = {key: 0 for key in ("exact", "whitespace_normalised", "miss", "excluded_overlap",
                                 "missing_source_id", "empty_quote", "malformed")}
    quote_counts = {key: 0 for key in ("exact", "whitespace_normalised", "miss", "excluded_overlap",
                                       "empty_quote", "source_id_not_in_pack")}
    per_source: dict[str, dict[str, Any]] = {
        sid: {"atoms": 0, "exact": 0, "whitespace_normalised": 0, "miss": 0, "excluded_overlap": 0,
              "empty_quote": 0, "quotes": 0} for sid in pack_ids}
    unknown_ids: dict[str, int] = {}
    quote_lengths: list[int] = []
    short = 0
    hash_checked = hash_mismatch = 0
    chunk_declared = chunk_wrong = 0
    paths_used: dict[str, int] = {}
    limit_violations: list[dict[str, Any]] = []

    for label, atom in load_records(args.atoms, args.records_key):
        row: dict[str, Any] = {"record": label}
        rows.append(row)
        if not isinstance(atom, dict):
            row.update(status="malformed", detail=str(atom) if isinstance(atom, Exception) else "not a JSON object")
            counts["malformed"] += 1
            continue
        if args.id_field and args.id_field in atom:
            row["atom_id"] = atom[args.id_field]
        sid = atom.get(args.source_field)
        row["source_id"] = sid
        pairs = None
        for path in quote_paths:
            pairs = collect_quotes(atom, path, args.chunk_key)
            if pairs is not None:
                paths_used[path] = paths_used.get(path, 0) + 1
                break
        if pairs is None:
            row.update(status="malformed", detail=f"no quote field (tried {quote_paths})")
            counts["malformed"] += 1
            continue
        row["evidence_count"] = len(pairs)
        declared_ids = [declared for _, declared in pairs]

        def breach(rule: str, detail: str) -> None:
            limit_violations.append({"record": label, "atom_id": row.get("atom_id"), "source_id": sid,
                                     "rule": rule, "detail": detail})

        if args.min_evidence is not None and len(pairs) < args.min_evidence:
            breach("min_evidence", f"{len(pairs)} evidence quote(s), fewer than {args.min_evidence}")
        if args.max_evidence is not None and len(pairs) > args.max_evidence:
            breach("max_evidence", f"{len(pairs)} evidence quote(s), more than {args.max_evidence}")
        if args.unique_chunks:
            if any(declared is None for declared in declared_ids):
                breach("unique_chunks", "an evidence entry declares no chunk id")
            repeated = sorted({str(d) for d in declared_ids if d is not None and declared_ids.count(d) > 1})
            if repeated:
                breach("unique_chunks", f"chunk id(s) used more than once: {repeated}")
        if args.max_quote_chars is not None:
            for position, (quote, _) in enumerate(pairs):
                if isinstance(quote, str) and len(quote) > args.max_quote_chars:
                    breach("max_quote_chars", f"quote {position} has {len(quote)} chars, more than {args.max_quote_chars}")
        known_sid: str | None = sid if isinstance(sid, str) and sid in segments else None
        if known_sid is not None:
            per_source[known_sid]["atoms"] += 1
            if args.hash_field and args.hash_field in atom and hashes.get(known_sid) is not None:
                hash_checked += 1
                if atom[args.hash_field] != hashes[known_sid]:
                    hash_mismatch += 1
                    row["source_hash_matches_pack"] = False
        else:
            unknown_ids[str(sid)] = unknown_ids.get(str(sid), 0) + 1
        details = []
        for quote_index, (quote, declared) in enumerate(pairs or [(None, None)]):
            detail: dict[str, Any] = {}
            details.append(detail)
            if not isinstance(quote, str) or not quote.strip():
                detail["status"] = "empty_quote"
            else:
                detail["quote_chars"] = len(quote)
                quote_lengths.append(len(quote))
                if len(quote) < args.min_quote_chars:
                    short += 1
                    detail["short_quote"] = True
                if known_sid is None:
                    detail["status"] = "source_id_not_in_pack"
                    detail["quote_found_in_pack_sources"] = [
                        other for other in pack_ids if find_quote(segments[other], quote)]
                else:
                    found = find_quote(segments[known_sid], quote, blocked[known_sid] if blocked else None)
                    if found is not None and "excluded_by" in found:
                        detail.update(status="excluded_overlap", match_kind=found["status"],
                                      chunk_id=found["chunk_id"], start=found["start"], end=found["end"],
                                      excluded_by=found["excluded_by"], quote_head=quote[:80])
                        violations.append({
                            "record": label, "atom_id": row.get("atom_id"), "source_id": sid,
                            "quote_index": quote_index, "quote_head": quote[:80], "match_kind": found["status"],
                            "chunk_id": found["chunk_id"], "start": found["start"], "end": found["end"],
                            "exclusion_indices": found["excluded_by"]})
                    elif found is None:
                        detail["status"] = "miss"
                        detail["quote_found_in_other_sources"] = [
                            other for other in pack_ids if other != sid and find_quote(segments[other], quote)]
                        detail["quote_head"] = quote[:80]
                    else:
                        detail.update(status=found["status"], chunk_id=found["chunk_id"],
                                      start=found["start"], end=found["end"])
                        span = slice(found["start"], found["end"])
                        width = found["end"] - found["start"]
                        masks[known_sid][found["segment"]][span] = b"\x01" * width
                        if found["status"] == "exact":
                            exact_masks[known_sid][found["segment"]][span] = b"\x01" * width
                    if declared is not None and check_declared:
                        chunk_declared += 1
                        detail["declared_chunk_id"] = declared
                        detail["in_declared_chunk"] = (chunk_source.get(declared) == sid
                                                       and quote in chunk_text.get(declared, ""))
                        if not detail["in_declared_chunk"]:
                            chunk_wrong += 1
            quote_counts[detail["status"]] += 1
            if known_sid is not None:
                per_source[known_sid]["quotes"] += 1
        if known_sid is None:
            row["status"] = "missing_source_id"
        else:
            row["status"] = max((detail["status"] for detail in details), key=RANK.__getitem__)
            per_source[known_sid][row["status"]] += 1
        counts[row["status"]] += 1
        if len(details) == 1:
            row.update({k: v for k, v in details[0].items() if k != "status"})
        else:
            row["quotes"] = details

    total_atoms = len(rows)
    matchable = {sid: sum(len(seg.text) for seg in segments[sid]) for sid in pack_ids}
    total_chars = sum(matchable.values())
    for sid in pack_ids:
        exact_cov = sum(sum(mask) for mask in exact_masks[sid])
        any_cov = sum(sum(mask) for mask in masks[sid])
        per_source[sid].update(
            source_chars=matchable[sid], chars_covered_exact=exact_cov, chars_covered_exact_or_whitespace=any_cov,
            fraction_covered_exact=round(exact_cov / matchable[sid], 4) if matchable[sid] else 0.0,
            fraction_covered_exact_or_whitespace=round(any_cov / matchable[sid], 4) if matchable[sid] else 0.0)
    covered_exact = sum(row["chars_covered_exact"] for row in per_source.values())
    covered_any = sum(row["chars_covered_exact_or_whitespace"] for row in per_source.values())

    quotable = quotable_counts(segments, blocked or {})
    quota: dict[str, Any] | None = None
    expected: dict[str, int | None] | None = explicit_quota
    largest: str | None = None
    if args.expect_largest is not None:
        if module_info is not None and module_info.get("shape") == "single_string":
            raise InputError("--expect-largest needs per-source text; the render function returned one string")
        ranked = sorted(pack_ids, key=lambda s: quotable[s]["quotable_chars"], reverse=True)
        if len(ranked) > 1 and quotable[ranked[0]]["quotable_chars"] == quotable[ranked[1]]["quotable_chars"]:
            failures.append(f"quota: sources {ranked[0]!r} and {ranked[1]!r} tie for largest; "
                            "state the quota with --expect-per-source instead")
        else:
            largest = ranked[0] if ranked else None
            expected = {s: (args.expect_largest if s == largest else args.expect_others) for s in pack_ids}
    if expected is not None or args.expect_total is not None:
        table = [{"source_id": s, "quotable_chars": quotable[s]["quotable_chars"],
                  "expected": expected.get(s) if expected else None, "actual": per_source[s]["atoms"],
                  "ok": expected is None or expected.get(s) is None or expected[s] == per_source[s]["atoms"]}
                 for s in pack_ids]
        wrong = [row for row in table if not row["ok"]]
        outside = total_atoms - sum(row["actual"] for row in table)
        quota = {"basis": "derived_largest" if args.expect_largest is not None else
                          ("per_source_spec" if explicit_quota is not None else "total_only"),
                 "largest_source_by_quotable_chars": largest, "per_source": table,
                 "expected_total": args.expect_total, "actual_total": total_atoms,
                 "records_not_counted_under_a_pack_source": outside,
                 "ok": not wrong and (args.expect_total is None or args.expect_total == total_atoms)}
        if wrong:
            failures.append("quota: per-source record counts differ from the expected quota: " + "; ".join(
                f"{row['source_id']} expected {row['expected']} got {row['actual']}" for row in table))
        if args.expect_total is not None and args.expect_total != total_atoms:
            failures.append(f"quota: expected {args.expect_total} record(s) in total, found {total_atoms}")
    if limit_violations:
        by_rule: dict[str, int] = {}
        for violation in limit_violations:
            by_rule[violation["rule"]] = by_rule.get(violation["rule"], 0) + 1
        failures.append(f"{len(limit_violations)} evidence-limit violation(s): {by_rule}; first: "
                        f"{limit_violations[0]['atom_id'] or limit_violations[0]['record']}: "
                        f"{limit_violations[0]['detail']}")
    if total_atoms == 0:
        failures.append("atom file contains no atoms")
    if counts["malformed"]:
        failures.append(f"{counts['malformed']} malformed atom line(s)")
    if counts["empty_quote"]:
        failures.append(f"{counts['empty_quote']} atom(s) with an empty quote")
    if counts["missing_source_id"]:
        failures.append(f"{counts['missing_source_id']} atom(s) name a source id that is not in the pack")
    if counts["miss"]:
        failures.append(f"{counts['miss']} atom(s) have a quote that does not occur in the named source")
    if violations:
        failures.append(f"{len(violations)} quote(s) overlap an excluded (non-quotable) span: " + "; ".join(
            f"{v['atom_id'] if v['atom_id'] is not None else v['record']} quote {v['quote_index']} "
            f"-> exclusion {v['exclusion_indices']}" for v in violations))
    if chunk_wrong:
        failures.append(f"{chunk_wrong} quote(s) are not an exact substring of the chunk they declare")
    if counts["whitespace_normalised"]:
        message = f"{counts['whitespace_normalised']} atom(s) have a quote that matches only after whitespace normalisation"
        (warnings if args.allow_whitespace else failures).append(message)
    empty_sources = [sid for sid in pack_ids if per_source[sid]["atoms"] == 0]
    if empty_sources:
        message = f"pack source(s) with no atoms: {empty_sources}"
        (failures if args.require_all_sources else warnings).append(message)
    if short:
        warnings.append(f"{short} quote(s) shorter than {args.min_quote_chars} chars; short quotes match trivially")
    if hash_mismatch:
        message = f"{hash_mismatch} of {hash_checked} atom {args.hash_field!r} value(s) differ from the pack content_sha256"
        (failures if args.strict_hash else warnings).append(message)

    return finish({
        "check": "atoms", "failures": failures, "warnings": warnings,
        "match_mode": mode,
        "match_mode_note": {
            "rendered_view": "quotes are matched against the rendered-view file for each source; pack chunk text "
                             "is not used for matching and declared chunk ids are not checked",
            "rendered_from_module": "quotes are matched against the output of the render function called on the "
                                    "pack; declared chunk ids are checked against the rendered chunks when the "
                                    "function returns chunks, and not checked otherwise",
            "pack_chunks": "quotes are matched against pack chunk text, adjacent chunks joined by a newline",
        }[mode],
        "declared_chunk_ids_checked": check_declared,
        "rendered_from_module": module_info,
        "rendered_view": {"directory": str(args.rendered_view), "sources": view_info} if view_info is not None else None,
        "exclusions": exclusions, "exclusion_violations": violations,
        "quota": quota,
        "evidence_limits": {"min_evidence": args.min_evidence, "max_evidence": args.max_evidence,
                            "unique_chunks": args.unique_chunks, "max_quote_chars": args.max_quote_chars},
        "evidence_limit_violations": limit_violations,
        "quotable_chars_per_source": {s: quotable[s]["quotable_chars"] for s in pack_ids},
        "fields": {"source": args.source_field, "quote_candidates": quote_paths, "quote_paths_used": paths_used,
                   "id": args.id_field, "hash": args.hash_field, "chunk_key": args.chunk_key},
        "atom_count": total_atoms, "status_counts": counts,
        "quote_count": sum(quote_counts.values()), "quote_status_counts": quote_counts,
        "declared_chunk_check": {"checked": chunk_declared, "not_in_declared_chunk": chunk_wrong},
        "exact_matches": counts["exact"], "whitespace_normalised_matches": counts["whitespace_normalised"],
        "excluded_overlaps": counts["excluded_overlap"],
        "not_matched": counts["miss"] + counts["missing_source_id"] + counts["empty_quote"] + counts["malformed"],
        "unknown_source_ids": unknown_ids,
        "pack_source_ids": pack_ids, "pack_sources_without_atoms": empty_sources,
        "per_source": per_source,
        "coverage": {
            "pack_chars": total_chars,
            "chars_covered_exact": covered_exact,
            "fraction_covered_exact": round(covered_exact / total_chars, 4) if total_chars else 0.0,
            "chars_covered_exact_or_whitespace": covered_any,
            "fraction_covered_exact_or_whitespace": round(covered_any / total_chars, 4) if total_chars else 0.0,
            "note": "union of accepted quote spans; denominator is the matched text (pack chunk text plus the "
                    "newlines joining adjacent chunks, or the rendered-view files), exclusions not subtracted",
        },
        "quote_chars": {"min": min(quote_lengths), "median": statistics.median(quote_lengths),
                        "max": max(quote_lengths), "total": sum(quote_lengths)} if quote_lengths else None,
        "source_hash_check": {"checked": hash_checked, "mismatched": hash_mismatch},
        "atoms": rows,
    })


# --------------------------------------------------------------------------
# prompts


def extract_task_block(text: str) -> tuple[str | None, str | None]:
    """Return (block, error). Markers must each be a whole line, once only."""
    lines = text.splitlines(keepends=True)
    starts = [i for i, line in enumerate(lines) if line.strip() == TASK_START]
    ends = [i for i, line in enumerate(lines) if line.strip() == TASK_END]
    if len(starts) != 1 or len(ends) != 1:
        return None, f"expected exactly one {TASK_START} line and one {TASK_END} line, found {len(starts)} and {len(ends)}"
    if ends[0] < starts[0]:
        return None, f"{TASK_END} appears before {TASK_START}"
    return "".join(lines[starts[0] + 1:ends[0]]), None


def cmd_prompts(args: argparse.Namespace) -> int:
    pack, _ = load_pack(args.pack)
    pack_ids = [source["id"] for source in pack["sources"]]
    forbid = args.forbid_file or DEFAULT_FORBID_FILE
    patterns = load_patterns(forbid)
    primary_count = len(patterns)
    patterns = patterns + extra_patterns(args.also_forbid)
    result_fragments, fragments_set_aside = split_pack_text(
        derived_fragments(args.derived_from, args.min_fragment_chars), pack, args.set_aside_text)
    try:
        id_regexes = [re.compile(p, re.IGNORECASE) for p in (args.id_regex or DEFAULT_ID_REGEXES)]
    except re.error as exc:
        raise InputError(f"invalid --id-regex: {exc}") from exc
    paths = {"task-only": args.task_only, "raw": args.raw, "atoms": args.atoms, "distill": args.distill}
    given: dict[str, str] = {name: str(path) for name, path in paths.items() if path}
    note_input("pack", args.pack)
    note_input("forbid_file", forbid)
    for name, path in given.items():
        note_input(f"prompt:{name}", path)

    failures: list[str] = []
    warnings: list[str] = []
    if not given:
        failures.append("no prompt files were supplied")
    if not primary_count:
        failures.append(f"forbid file {forbid} contains no patterns; the leak scan would be a no-op")
    missing = [name for name in CONDITIONS if name not in given]
    if missing and given:
        (failures if args.require_all else warnings).append(f"conditions not supplied, not checked: {missing}")

    conditions: dict[str, Any] = {}
    blocks: dict[str, str] = {}
    for name, path in given.items():
        text = read_text(path)
        block, error = extract_task_block(text)
        row: dict[str, Any] = {"path": str(path), "chars": len(text), "sha256": sha256_text(text)}
        if error is not None or block is None:
            error = error or "task block could not be extracted"
            failures.append(f"{name}: {error}")
            row.update(task_block_found=False, task_block_error=error)
        else:
            blocks[name] = block
            row.update(task_block_found=True, task_block_chars=len(block), task_block_sha256=sha256_text(block),
                       chars_outside_task_block=len(text) - len(block))

        present = [sid for sid in pack_ids if id_occurs(text, sid)]
        other = sorted({m.group(0) for rx in id_regexes for m in rx.finditer(text)
                        if not any(m.group(0).lower() == sid.lower() for sid in pack_ids)})
        row["pack_source_ids_present"] = present
        row["pack_source_ids_absent"] = [sid for sid in pack_ids if sid not in present]
        row["other_id_like_tokens"] = other
        if name == "task-only":
            lowered = normalise_ws(text.lower())[0]
            titles = [s["id"] for s in pack["sources"] if isinstance(s.get("title"), str) and s["title"].strip()
                      and normalise_ws(s["title"].lower())[0] in lowered]
            urls = [s["id"] for s in pack["sources"] if isinstance(s.get("url"), str) and s["url"].strip()
                    and s["url"].lower() in text.lower()]
            row["pack_source_titles_present"] = titles
            row["pack_source_urls_present"] = urls
            if present:
                failures.append(f"task-only: mentions pack source id(s) {present}")
            if other:
                failures.append(f"task-only: contains source-id-like token(s) {other}")
            if titles:
                failures.append(f"task-only: contains the title of pack source(s) {titles}")
            if urls:
                failures.append(f"task-only: contains the url of pack source(s) {urls}")
        else:
            if row["pack_source_ids_absent"]:
                failures.append(f"{name}: does not reference pack source id(s) {row['pack_source_ids_absent']}")
            if other:
                failures.append(f"{name}: references id-like token(s) not in the pack: {other}")
            if name == "raw":
                chunks = pack["chunks"]
                verbatim = [c.get("id") for c in chunks if c["text"] in text]
                row["pack_chunks_verbatim"] = len(verbatim)
                row["pack_chunks_not_verbatim"] = [c.get("id") for c in chunks if c.get("id") not in verbatim]
                row["pack_chunk_chars_verbatim"] = sum(len(c["text"]) for c in chunks if c.get("id") in verbatim)

        if result_fragments:
            flat = normalise_ws(text)[0].lower()
            row["derived_fragments_found"] = [{"file": name_, "fragment": piece}
                                              for name_, piece in result_fragments if piece.lower() in flat]
            if row["derived_fragments_found"]:
                failures.append(f"{name}: contains {len(row['derived_fragments_found'])} fragment(s) of result "
                                f"documents, first from {row['derived_fragments_found'][0]['file']}: "
                                f"{row['derived_fragments_found'][0]['fragment'][:80]!r}")
        hits = scan_forbidden(text, patterns)
        row["forbidden_hits"] = hits
        if hits:
            found = sorted({hit["match"] for hit in hits})
            failures.append(f"{name}: {len(hits)} forbidden-pattern hit(s): {found}")
        conditions[name] = row

    distinct = sorted({sha256_text(block) for block in blocks.values()})
    identical = len(distinct) == 1 and len(blocks) == len(given)
    if len(distinct) > 1:
        groups = {digest: [n for n, b in blocks.items() if sha256_text(b) == digest] for digest in distinct}
        same_after_ws = len({normalise_ws(block)[0] for block in blocks.values()}) == 1
        failures.append("task blocks differ between conditions: "
                        + "; ".join(f"{names} = {digest[:12]}" for digest, names in groups.items())
                        + (" (identical after whitespace normalisation)" if same_after_ws else ""))
    for name, block in blocks.items():
        if not block.strip():
            failures.append(f"{name}: task block is empty")
    if len(given) == 1:
        warnings.append("only one condition supplied; the task block was not compared with anything")

    sizes = {name: row["chars"] for name, row in conditions.items()}
    return finish({
        "check": "prompts", "failures": failures, "warnings": warnings,
        "markers": {"start": TASK_START, "end": TASK_END},
        "forbid_file": str(forbid), "also_forbid_files": [str(Path(x).resolve()) for x in (args.also_forbid or [])],
        "forbidden_pattern_count": len(patterns),
        "derived_from_files": [str(Path(x).resolve()) for x in (args.derived_from or [])],
        "derived_fragment_count": len(result_fragments),
        "derived_fragments_set_aside_as_pack_text": fragments_set_aside,
        "id_regexes": [rx.pattern for rx in id_regexes],
        "pack_source_ids": pack_ids,
        "conditions_checked": list(given), "conditions_missing": missing,
        "task_block_identical": identical if given else None,
        "task_block_sha256s": distinct,
        "chars_per_condition": sizes,
        "conditions": conditions,
    })


# --------------------------------------------------------------------------
# prep-prompts


def extra_patterns(paths: list[str] | None) -> list[tuple[str, re.Pattern[str]]]:
    patterns: list[tuple[str, re.Pattern[str]]] = []
    for path in paths or []:
        note_input("also_forbid_file", path)
        loaded = load_patterns(path)
        if not loaded:
            raise InputError(f"--also-forbid file {path} contains no patterns")
        patterns.extend(loaded)
    return patterns


def json_strings(text: str) -> str:
    """All string values of a JSON document joined by newlines; the text itself if not JSON."""
    try:
        data = json.loads(text)
    except ValueError:
        return text
    found: list[str] = []

    def walk(value: Any) -> None:
        if isinstance(value, str):
            found.append(value)
        elif isinstance(value, dict):
            for item in value.values():
                walk(item)
        elif isinstance(value, list):
            for item in value:
                walk(item)

    walk(data)
    return "\n".join(found)


def split_pack_text(fragments: list[tuple[str, str]], pack: dict[str, Any],
                    legitimate: list[str] | None = None) -> tuple[list[tuple[str, str]], int]:
    """Set aside fragments that are themselves pack source text.

    A result document that quotes the sources (a fidelity review, say) yields
    fragments that any prompt showing the sources must contain. Those cannot be
    told apart from source content, so they are not searched for; the count of
    fragments set aside is reported.
    """
    source = normalise_ws("\n".join(chunk["text"] for chunk in pack["chunks"]))[0].lower()
    titles = normalise_ws("\n".join(str(s.get("title", "")) for s in pack["sources"]))[0].lower()
    allowed = [source, titles]
    for path in legitimate or []:
        # Text that a prompt is meant to carry (a prepared artifact, say). A result
        # document that repeats it cannot be told apart from the artifact itself.
        note_input("set_aside_text_file", path)
        allowed.append(normalise_ws(json_strings(read_text(path)))[0].lower())
    kept = [(name, piece) for name, piece in fragments
            if not any(piece.lower() in text for text in allowed)]
    return kept, len(fragments) - len(kept)


def derived_fragments(paths: list[str] | None, minimum: int) -> list[tuple[str, str]]:
    """(file name, fragment) pairs: sentence-sized pieces of result documents."""
    found: list[tuple[str, str]] = []
    for path in paths or []:
        note_input("derived_from_file", path)
        text = read_text(path)
        try:
            # For a JSON document, search for its string values (unescaped), not its syntax.
            strings: list[str] = []

            def walk(value: Any) -> None:
                if isinstance(value, str):
                    strings.append(value)
                elif isinstance(value, dict):
                    for item in value.values():
                        walk(item)
                elif isinstance(value, list):
                    for item in value:
                        walk(item)

            walk(json.loads(text))
            pieces = sorted({piece for value in strings for piece in task_fragments(value, minimum)})
        except ValueError:
            pieces = task_fragments(text, minimum)
        if not pieces:
            raise InputError(f"--derived-from file {path} yielded no fragments of {minimum}+ characters")
        found.extend((Path(path).name, piece) for piece in pieces)
    return found


def task_fragments(text: str, minimum: int) -> list[str]:
    """Sentence-like pieces of a task statement, long enough to be distinctive."""
    pieces = [normalise_ws(piece)[0] for piece in re.split(r"(?<=[.;:])\s+|\n+", text)]
    return sorted({piece for piece in pieces if len(piece) >= minimum})


def cmd_prep_prompts(args: argparse.Namespace) -> int:
    """Preparation prompts must show the sources and nothing of the downstream task."""
    pack, _ = load_pack(args.pack)
    pack_ids: list[str] = [source["id"] for source in pack["sources"]]
    forbid = args.forbid_file or DEFAULT_FORBID_FILE
    blind = args.blind_file or DEFAULT_BLIND_FILE
    forbidden, blind_patterns = load_patterns(forbid), load_patterns(blind)
    primary_count = len(forbidden)
    forbidden = forbidden + extra_patterns(args.also_forbid)
    result_fragments, fragments_set_aside = split_pack_text(
        derived_fragments(args.derived_from, args.min_fragment_chars), pack, args.set_aside_text)
    marker = args.source_marker.encode("utf-8").decode("unicode_escape") if args.source_marker else DEFAULT_SOURCE_MARKER
    note_input("pack", args.pack)
    note_input("prompts", args.prompts)
    note_input("forbid_file", forbid)
    note_input("blind_file", blind)
    note_input("plan", args.plan)
    note_input("manifest", args.manifest)
    try:
        prompts = json.loads(read_text(args.prompts))
    except ValueError as exc:
        raise InputError(f"{args.prompts} is not JSON: {exc}") from exc
    if not isinstance(prompts, dict) or not prompts or not all(isinstance(v, str) for v in prompts.values()):
        raise InputError(f"{args.prompts} must be a JSON object mapping a prompt name to its text")
    try:
        id_regexes = [re.compile(p, re.IGNORECASE) for p in (args.id_regex or DEFAULT_ID_REGEXES)]
    except re.error as exc:
        raise InputError(f"invalid --id-regex: {exc}") from exc

    failures: list[str] = []
    warnings: list[str] = []
    if not primary_count:
        failures.append(f"forbid file {forbid} contains no patterns")
    if not blind_patterns:
        failures.append(f"blind file {blind} contains no patterns")

    fragments: list[str] = []
    plan_text_scan: dict[str, Any] | None = None
    if args.plan:
        try:
            plan = json.loads(read_text(args.plan))
        except ValueError as exc:
            raise InputError(f"{args.plan} is not JSON: {exc}") from exc
        for key in [k.strip() for k in args.plan_keys.split(",") if k.strip()]:
            if not isinstance(plan, dict) or not isinstance(plan.get(key), str):
                raise InputError(f"{args.plan} has no string field {key!r}")
            fragments.extend(task_fragments(plan[key], args.min_fragment_chars))
            # The plan's task text is itself model-facing later: scan it for results now.
            flat = normalise_ws(plan[key])[0].lower()
            scan = {"chars": len(plan[key]), "sha256": sha256_text(plan[key]),
                    "forbidden_hits": scan_forbidden(plan[key], forbidden),
                    "derived_fragments_found": [{"file": file_name, "fragment": piece}
                                                for file_name, piece in result_fragments if piece.lower() in flat]}
            plan_text_scan = plan_text_scan or {}
            plan_text_scan[key] = scan
            if scan["forbidden_hits"]:
                failures.append(f"plan field {key!r}: forbidden-pattern hit(s): "
                                f"{sorted({h['match'] for h in scan['forbidden_hits']})}")
            if scan["derived_fragments_found"]:
                failures.append(f"plan field {key!r}: contains {len(scan['derived_fragments_found'])} fragment(s) "
                                "of result documents")
        if not fragments:
            failures.append("the plan's task text yielded no fragments to search for")
    manifest_prompts: dict[str, Any] | None = None
    if args.manifest:
        try:
            manifest = json.loads(read_text(args.manifest))
        except ValueError as exc:
            raise InputError(f"{args.manifest} is not JSON: {exc}") from exc
        manifest_prompts = manifest.get("prompts") if isinstance(manifest, dict) else None
        if not isinstance(manifest_prompts, dict):
            raise InputError(f"{args.manifest} has no 'prompts' object")
        if set(manifest_prompts) != set(prompts):
            failures.append(f"manifest binds prompts {sorted(manifest_prompts)}, file holds {sorted(prompts)}")
    rendered_chunks: list[dict[str, Any]] | None = None
    module_info: dict[str, Any] | None = None
    if args.rendered_from_module:
        note_input("render_module", args.rendered_from_module.rpartition(":")[0])
        _, rendered_chunks, module_info, bad, notes = render_with_module(
            args.rendered_from_module, pack, build_segments(pack))
        failures.extend(bad)
        warnings.extend(notes)
        if rendered_chunks is None:
            raise InputError("prep-prompts needs a render function that returns chunks")

    requirements: list[tuple[str, re.Pattern[str]]] = []
    if args.must_state:
        note_input("must_state_file", args.must_state)
        for number, line in enumerate(read_text(args.must_state).splitlines(), 1):
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            label, separator, pattern = line.partition(" :: ")
            if not separator or not label.strip() or not pattern.strip():
                raise InputError(f"{args.must_state}:{number}: expected 'label :: regex'")
            try:
                requirements.append((label.strip(), re.compile(pattern.strip(), re.IGNORECASE | re.DOTALL)))
            except re.error as exc:
                raise InputError(f"{args.must_state}:{number}: invalid regex: {exc}") from exc
        if not requirements:
            raise InputError(f"--must-state file {args.must_state} lists no requirements")

    rows: dict[str, Any] = {}
    blocks: dict[str, str] = {}
    for name, text in prompts.items():
        row: dict[str, Any] = {"chars": len(text), "utf8_bytes": len(text.encode("utf-8")), "sha256": sha256_text(text)}
        rows[name] = row
        if marker in text:
            instruction, block = text.split(marker, 1)
            blocks[name] = block
            row.update(source_marker_found=True, instruction_chars=len(instruction), instruction=instruction,
                       source_block_chars=len(block), source_block_sha256=sha256_text(block))
        else:
            instruction = text
            row.update(source_marker_found=False)
            failures.append(f"{name}: source marker not found, so instruction and source text cannot be told apart")
        if TASK_START in text or TASK_END in text:
            failures.append(f"{name}: contains a task-block marker")
        if requirements:
            row["required_statements"] = {label: bool(pattern.search(instruction)) for label, pattern in requirements}
            for label, present in row["required_statements"].items():
                if not present:
                    failures.append(f"{name}: instruction does not state a rule the validator enforces: {label}")
        row["forbidden_hits"] = scan_forbidden(text, forbidden)
        if row["forbidden_hits"]:
            failures.append(f"{name}: forbidden-pattern hit(s): {sorted({h['match'] for h in row['forbidden_hits']})}")
        row["task_term_hits_in_instruction"] = scan_forbidden(instruction, blind_patterns)
        if row["task_term_hits_in_instruction"]:
            failures.append(f"{name}: task term(s) in the instruction text: "
                            f"{sorted({h['match'] for h in row['task_term_hits_in_instruction']})}")
        normalised = normalise_ws(text)[0].lower()
        row["task_fragments_found"] = [fragment for fragment in fragments if fragment.lower() in normalised]
        if row["task_fragments_found"]:
            failures.append(f"{name}: contains {len(row['task_fragments_found'])} fragment(s) of the task statement, "
                            f"first: {row['task_fragments_found'][0][:80]!r}")
        row["derived_fragments_found"] = [{"file": file_name, "fragment": piece}
                                          for file_name, piece in result_fragments if piece.lower() in normalised]
        if row["derived_fragments_found"]:
            failures.append(f"{name}: contains {len(row['derived_fragments_found'])} fragment(s) of result documents, "
                            f"first from {row['derived_fragments_found'][0]['file']}: "
                            f"{row['derived_fragments_found'][0]['fragment'][:80]!r}")
        row["pack_source_ids_absent"] = [sid for sid in pack_ids if not id_occurs(text, sid)]
        if row["pack_source_ids_absent"]:
            failures.append(f"{name}: does not reference pack source id(s) {row['pack_source_ids_absent']}")
        row["other_id_like_tokens"] = sorted({m.group(0) for rx in id_regexes for m in rx.finditer(text)
                                              if not any(m.group(0).lower() == sid.lower() for sid in pack_ids)})
        if row["other_id_like_tokens"]:
            failures.append(f"{name}: references id-like token(s) not in the pack: {row['other_id_like_tokens']}")
        if rendered_chunks is not None:
            absent = [chunk.get("id") for chunk in rendered_chunks if chunk["text"] not in text]
            row["rendered_chunks_verbatim"] = len(rendered_chunks) - len(absent)
            row["rendered_chunks_not_verbatim"] = absent
            if absent:
                failures.append(f"{name}: rendered chunk(s) not present verbatim: {absent}")
        if manifest_prompts is not None and isinstance(manifest_prompts.get(name), dict):
            bound = manifest_prompts[name]
            row["manifest_sha256_matches"] = bound.get("sha256") == row["sha256"]
            row["manifest_chars_match"] = bound.get("chars") == row["chars"]
            if not (row["manifest_sha256_matches"] and row["manifest_chars_match"]):
                failures.append(f"{name}: sha256 or character count differs from the manifest")
    identical = len(blocks) == len(prompts) and len({sha256_text(b) for b in blocks.values()}) == 1
    if len(prompts) > 1 and not identical:
        failures.append("source blocks are not byte-identical across the preparation prompts")
    if len(prompts) == 1:
        warnings.append("only one preparation prompt; the source block was not compared with anything")
    return finish({
        "check": "prep-prompts", "failures": failures, "warnings": warnings,
        "prompt_names": list(prompts), "source_marker": marker,
        "source_block_identical": identical if len(prompts) > 1 else None,
        "forbidden_pattern_count": len(forbidden), "task_term_pattern_count": len(blind_patterns),
        "also_forbid_files": [str(Path(x).resolve()) for x in (args.also_forbid or [])],
        "derived_from_files": [str(Path(x).resolve()) for x in (args.derived_from or [])],
        "derived_fragment_count": len(result_fragments),
        "derived_fragments_set_aside_as_pack_text": fragments_set_aside,
        "task_fragment_count": len(fragments),
        "required_statement_count": len(requirements),
        "chars_per_prompt": {name: row["chars"] for name, row in rows.items()},
        "plan_task_text_scan": plan_text_scan,
        "rendered_from_module": module_info, "prompts": rows,
    })


# --------------------------------------------------------------------------
# receipt

HEADLINE_KEYS = {
    "pack": ("schema_version", "source_count", "chunk_count", "total_chunk_chars", "recorded_digest",
             "digest_matches", "canonical_pack_sha256", "abstract_only_sources", "full_text_sources"),
    "atoms": ("match_mode", "atom_count", "quote_count", "status_counts", "exact_matches",
              "whitespace_normalised_matches", "not_matched", "excluded_overlaps", "declared_chunk_check",
              "pack_sources_without_atoms", "evidence_limits", "quotable_chars_per_source"),
    "prep-prompts": ("also_forbid_files", "derived_from_files", "derived_fragment_count",
                     "derived_fragments_set_aside_as_pack_text", "prompt_names", "source_block_identical", "chars_per_prompt", "forbidden_pattern_count",
                     "task_term_pattern_count", "task_fragment_count"),
    "prompts": ("also_forbid_files", "derived_from_files", "derived_fragment_count",
                "derived_fragments_set_aside_as_pack_text", "conditions_checked", "conditions_missing", "task_block_identical", "task_block_sha256s",
                "chars_per_condition", "forbidden_pattern_count"),
}


def headline(report: dict[str, Any]) -> dict[str, Any]:
    kind = report.get("check")
    out = {key: report.get(key) for key in HEADLINE_KEYS.get(str(kind), ()) if key in report}
    if kind == "pack" and isinstance(report.get("exclusions"), dict):
        out["quotable_chars_per_source"] = {sid: row["quotable_chars"]
                                            for sid, row in report["exclusions"]["per_source"].items()}
    if kind == "atoms":
        out["records_per_source"] = {sid: row.get("atoms") for sid, row in (report.get("per_source") or {}).items()}
        out["quota_ok"] = report["quota"]["ok"] if isinstance(report.get("quota"), dict) else None
        out["exclusion_violation_count"] = len(report.get("exclusion_violations") or [])
        out["evidence_limit_violation_count"] = len(report.get("evidence_limit_violations") or [])
    if kind == "prep-prompts":
        rows = report.get("prompts") or {}
        out["forbidden_hit_count"] = sum(len(row.get("forbidden_hits") or []) for row in rows.values())
        out["task_term_hit_count"] = sum(len(row.get("task_term_hits_in_instruction") or []) for row in rows.values())
        scans = report.get("plan_task_text_scan") or {}
        out["plan_task_text_sha256s"] = {key: row.get("sha256") for key, row in scans.items()}
        out["plan_task_text_forbidden_hit_count"] = sum(len(row.get("forbidden_hits") or []) for row in scans.values())
        out["plan_task_text_derived_fragment_count"] = sum(len(row.get("derived_fragments_found") or [])
                                                           for row in scans.values())
        out["task_fragment_hit_count"] = sum(len(row.get("task_fragments_found") or []) for row in rows.values())
        out["prompt_sha256s"] = {name: row.get("sha256") for name, row in rows.items()}
        out["required_statements_missing"] = {name: [label for label, present in (row.get("required_statements") or {}).items()
                                                     if not present] for name, row in rows.items()}
        out["source_block_sha256s"] = sorted({row.get("source_block_sha256") for row in rows.values()
                                              if row.get("source_block_sha256")})
    if kind == "prompts":
        out["forbidden_hit_count"] = sum(len(row.get("forbidden_hits") or [])
                                         for row in (report.get("conditions") or {}).values())
    return out


def cmd_receipt(args: argparse.Namespace) -> int:
    out = Path(args.out)
    if out.exists() or out.is_symlink():
        raise InputError(f"refusing to overwrite existing receipt {out}")
    failures: list[str] = []
    checks: dict[str, Any] = {}
    files: dict[str, dict[str, Any]] = {}

    def bind(entry: dict[str, Any], role: str, check: str | None) -> None:
        known = files.setdefault(entry["path"], {"path": entry["path"], "sha256": entry["sha256"],
                                                 "bytes": entry["bytes"], "roles": []})
        tag = f"{check}:{role}" if check else role
        if tag not in known["roles"]:
            known["roles"].append(tag)

    for item in args.reports:
        name, separator, report_path = item.partition("=")
        if not separator or not name or not report_path:
            raise InputError(f"receipt: expected NAME=REPORT.json, got {item!r}")
        if name in checks:
            raise InputError(f"receipt: check name {name!r} given twice")
        try:
            report = json.loads(read_text(report_path))
        except ValueError as exc:
            raise InputError(f"receipt: {report_path} is not JSON: {exc}") from exc
        if not isinstance(report, dict) or not isinstance(report.get("ok"), bool) or "check" not in report:
            raise InputError(f"receipt: {report_path} is not a parity_check.py report")
        if Path(report_path).resolve() == out.resolve():
            raise InputError("receipt: --out is one of the reports")
        bind(file_entry(report_path), "report", name)
        changed = []
        for recorded in report.get("inputs") or []:
            try:
                current = file_entry(recorded["path"])
            except InputError:
                changed.append(f"{recorded['path']} (missing)")
                continue
            if current["sha256"] != recorded.get("sha256"):
                changed.append(recorded["path"])
            bind(current, recorded.get("role", "input"), name)
        if changed:
            failures.append(f"{name}: input file(s) changed or missing since the check ran: {changed}")
        checker = report.get("checker") or {}
        checker_now = file_entry(__file__)
        same_checker = checker.get("sha256") == checker_now["sha256"]
        if not same_checker:
            failures.append(f"{name}: report was produced by a different parity_check.py "
                            f"({checker.get('sha256')}) than the one writing this receipt")
        if "error" in report:
            failures.append(f"{name}: the check could not run: {report['error']}")
        elif not report["ok"]:
            failures.append(f"{name}: check failed with {len(report.get('failures') or [])} failure(s)")
        checks[name] = {
            "check": report["check"], "ok": report["ok"], "report_path": str(Path(report_path).resolve()),
            "report_sha256": file_entry(report_path)["sha256"],
            "command": report.get("argv"), "produced_by_this_checker": same_checker,
            "inputs_unchanged": not changed,
            "failure_count": len(report.get("failures") or []), "warning_count": len(report.get("warnings") or []),
            "failures": report.get("failures") or ([report["error"]] if "error" in report else []),
            "warnings": report.get("warnings") or [],
            "headline": headline(report),
        }
    for extra in args.input or []:
        bind(file_entry(extra), "listed_input", None)
    forbid = args.forbid_file or DEFAULT_FORBID_FILE
    receipt = {
        "receipt": "parity_check.receipt.v1", "ok": not failures and bool(checks), "failures": failures,
        "created_utc": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "command": ["parity_check.py", *RUN["argv"]],
        "checker": file_entry(__file__), "forbidden_patterns_file": file_entry(forbid),
        "checks": checks, "files": sorted(files.values(), key=lambda row: row["path"]),
        "scope": "Integrity and parity checks only; see CHECKER.md limits. Says nothing about whether atoms or "
                 "distillations are faithful readings, or about paraphrased leakage.",
    }
    text = json.dumps(receipt, indent=2, ensure_ascii=False) + "\n"
    try:
        with open(out, "x", encoding="utf-8", newline="") as handle:
            handle.write(text)
    except FileExistsError as exc:
        raise InputError(f"refusing to overwrite existing receipt {out}") from exc
    except OSError as exc:
        raise InputError(f"cannot write receipt {out}: {exc}") from exc
    sys.stdout.write(text)
    return 0 if receipt["ok"] else 1


# --------------------------------------------------------------------------
# cli


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="parity_check.py", description=(__doc__ or "").split("\n\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("pack", help="summarise and self-check a source pack")
    p.add_argument("pack")
    p.add_argument("--root", help="directory holding the source files named by each source 'path'; "
                                  "if given, file hashes are compared with content_sha256")
    p.add_argument("--forbid-file", help="also report forbidden-pattern hits inside the pack text "
                                         "(default: forbidden_patterns.txt beside this script, if present)")
    p.add_argument("--exclude-file", help="JSON list of non-quotable spans (chunk_id or source_id, text, sha256); "
                                          "verified against the pack, then quotable characters are reported")
    p.add_argument("--rendered-from-module", metavar="PATH:FUNC",
                   help="import PATH (this executes it), call FUNC(pack) and report how its output differs "
                        "from the pack text")
    p.set_defaults(func=cmd_pack)

    p = sub.add_parser("atoms", help="check atom source ids and quotes against the pack")
    p.add_argument("pack")
    p.add_argument("atoms")
    p.add_argument("--source-field", default="source_id")
    p.add_argument("--quote-field", default="source_quote,evidence.quote",
                   help="comma-separated candidate paths, first one present in an atom is used; a dotted "
                        "path fans out over lists, so 'evidence.quote' reads every evidence[i].quote")
    p.add_argument("--chunk-key", default="chunk_id",
                   help="if the object holding a nested quote also has this key, the quote must be an exact "
                        "substring of that pack chunk ('' to skip)")
    p.add_argument("--records-key", help="for a JSON-object atom file, the key holding the list of atoms "
                                         "(default: first of atoms, distillations, records)")
    p.add_argument("--id-field", default="id", help="optional atom identifier field, echoed if present")
    p.add_argument("--hash-field", default="source_hash",
                   help="if an atom has this field it is compared with the pack content_sha256 ('' to skip)")
    p.add_argument("--strict-hash", action="store_true", help="treat a source-hash mismatch as a failure")
    p.add_argument("--allow-whitespace", action="store_true",
                   help="whitespace-normalised matches become warnings instead of failures")
    p.add_argument("--require-all-sources", action="store_true",
                   help="fail if any pack source has no atoms")
    p.add_argument("--min-quote-chars", type=int, default=20, help="warn about quotes shorter than this")
    p.add_argument("--expect-per-source", metavar="SPEC",
                   help="expected records per source, e.g. 'sni-method=4,*=2'; sources not named and with no "
                        "'*' default are not checked")
    p.add_argument("--expect-total", type=int, metavar="N", help="expected number of records in the file")
    p.add_argument("--expect-largest", type=int, metavar="N",
                   help="expected records for the source with the most quotable characters (after exclusions "
                        "or in the rendered text); use with --expect-others")
    p.add_argument("--expect-others", type=int, metavar="M", help="expected records for every other source")
    p.add_argument("--min-evidence", type=int, metavar="K", help="fail a record with fewer evidence quotes")
    p.add_argument("--max-evidence", type=int, metavar="K", help="fail a record with more evidence quotes")
    p.add_argument("--unique-chunks", action="store_true",
                   help="fail a record whose evidence entries repeat a chunk id or omit one")
    p.add_argument("--max-quote-chars", type=int, metavar="K", help="fail a quote longer than this")
    basis = p.add_mutually_exclusive_group()
    basis.add_argument("--exclude-file",
                       help="JSON list of non-quotable spans (chunk_id or source_id, text, sha256 of the UTF-8 "
                            "text); each is verified against the pack, and a quote overlapping one fails")
    basis.add_argument("--rendered-from-module", metavar="PATH:FUNC",
                       help="import PATH (this executes it) and call FUNC(pack); quotes are matched against "
                            "what it returns: {'chunks': [...]}, a list of chunks, {source_id: text} or a string")
    basis.add_argument("--rendered-view",
                       help="directory with one text file per source id (named ID or ID.ext); quotes are "
                            "matched against these files instead of the pack chunk text")
    p.set_defaults(func=cmd_atoms)

    p = sub.add_parser("prompts", help="check task-block parity, source ids and leaks across prompt files")
    p.add_argument("pack")
    p.add_argument("--raw")
    p.add_argument("--atoms")
    p.add_argument("--distill")
    p.add_argument("--task-only", dest="task_only")
    p.add_argument("--forbid-file", help=f"one regex per line (default: {DEFAULT_FORBID_FILE.name} beside this script)")
    p.add_argument("--id-regex", action="append",
                   help="regex for id-like tokens that would be foreign sources; repeatable; replaces the defaults")
    p.add_argument("--also-forbid", action="append", metavar="FILE",
                   help="a further pattern file scanned together with --forbid-file; repeatable")
    p.add_argument("--derived-from", action="append", metavar="FILE",
                   help="a result document; no sentence-sized fragment of it may occur in any prompt; repeatable")
    p.add_argument("--set-aside-text", action="append", metavar="FILE",
                   help="text a prompt is meant to carry (e.g. a prepared artifact); result-document fragments "
                        "found in it are set aside like pack text; JSON files contribute their string values")
    p.add_argument("--min-fragment-chars", type=int, default=30, help="shortest fragment searched for")
    p.add_argument("--require-all", action="store_true", help="fail if any of the four conditions is not supplied")
    p.set_defaults(func=cmd_prompts)

    p = sub.add_parser("prep-prompts", help="check preparation prompts for task blindness and source parity")
    p.add_argument("pack")
    p.add_argument("prompts", help="JSON object mapping a prompt name to its full text")
    p.add_argument("--forbid-file", help=f"result patterns, scanned in the whole prompt (default: {DEFAULT_FORBID_FILE.name})")
    p.add_argument("--blind-file", help="task-term patterns, scanned in the instruction text only "
                                        f"(default: {DEFAULT_BLIND_FILE.name})")
    p.add_argument("--source-marker", help="text that separates instruction from source material; backslash "
                                           "escapes allowed (default: a 'CANONICAL SOURCES' line after a blank line)")
    p.add_argument("--plan", help="JSON file holding the downstream task statement; no fragment of it may appear")
    p.add_argument("--plan-keys", default="task,grammar", help="string fields of --plan to treat as task text")
    p.add_argument("--min-fragment-chars", type=int, default=30, help="shortest task fragment searched for")
    p.add_argument("--manifest", help="JSON file whose 'prompts' object binds sha256 and chars per prompt")
    p.add_argument("--must-state", metavar="FILE",
                   help="lines of 'label :: regex'; every regex must match each prompt's instruction text")
    p.add_argument("--rendered-from-module", metavar="PATH:FUNC",
                   help="every chunk this function renders must appear verbatim in each prompt")
    p.add_argument("--id-regex", action="append", help="as for the prompts subcommand")
    p.add_argument("--also-forbid", action="append", metavar="FILE",
                   help="a further pattern file scanned together with --forbid-file; repeatable")
    p.add_argument("--derived-from", action="append", metavar="FILE",
                   help="a result document; no sentence-sized fragment of it may occur in any prompt; repeatable")
    p.add_argument("--set-aside-text", action="append", metavar="FILE",
                   help="text a prompt is meant to carry (e.g. a prepared artifact); result-document fragments "
                        "found in it are set aside like pack text; JSON files contribute their string values")
    p.set_defaults(func=cmd_prep_prompts)

    p = sub.add_parser("receipt", help="bind a set of saved reports and their input files into one receipt file")
    p.add_argument("reports", nargs="+", metavar="NAME=REPORT.json",
                   help="a saved JSON report from pack, atoms or prompts, under a name of your choice")
    p.add_argument("--out", required=True, help="receipt file to create; an existing file is never overwritten")
    p.add_argument("--input", action="append", metavar="PATH",
                   help="an additional file to hash into the receipt; repeatable")
    p.add_argument("--forbid-file", help="forbidden-patterns file to hash (default: the one beside this script)")
    p.set_defaults(func=cmd_receipt)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    RUN["argv"] = list(sys.argv[1:] if argv is None else argv)
    RUN["inputs"] = []
    try:
        return args.func(args)
    except InputError as exc:
        json.dump({"check": args.command, "ok": False, "error": str(exc)}, sys.stdout, indent=2, ensure_ascii=False)
        sys.stdout.write("\n")
        return 2


if __name__ == "__main__":
    sys.exit(main())
