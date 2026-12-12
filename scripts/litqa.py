#!/usr/bin/env python3
"""litqa v5.1.2: Lean, evidence-anchored scientific literature QA CLI (Python stdlib only).

Subcommands:
  prep     [--input /input] [--case ...] [--work /app/work] [--out /app/output]
           Ingest case.json + companion files under /input, validate paragraph manifest,
           split multi-part questions (a)(b)(c), run 5 core + 3 silent-when-clean radars
           (scan.json), build <=6800-char / <=7200-byte chunks, write early skeleton
           result.json, print <=7.4KB UTF-8 digest with CASE_INSTRUCTION, TASK_MD, CHUNKS & PACE.
  read     N [M] [--work /app/work] [--force]
           Print reading chunk N (or N..M, strictly <=7400 UTF-8 bytes) and log read paragraphs.
           Enforces closed-loop [PACE] hard gate at >=420s if 0 drafts written.
  show     ID[@seg] [ID2 ...] [--sents] [--work /app/work]
           Print full paragraph(s) (with optional sentence indices for compact refs); logged.
  grep     REGEX [--max K] [--work /app/work]
           Smart-case regex search across all paragraphs (supports -i/-E/-F/-n/-e); <=7400 B; logged.
  scan     [module] [--work /app/work]
           Inspect radar pre-screen findings saved in scan.json.
  template [--work /app/work]
           Print compact pre-filled per-question JSON skeleton with exact question_ids & parts.
  final    [--work /app/work] [--out /app/output] [--strict] [--auto-quote] [--force]
           Merge ans_*.json + patch_*.json overrides, expand refs/@groups, run lossless
           verbatim + superscript/LaTeX + '...' elided (expanded to contiguous L1_elided_part)
           + line-safe fuzzy quote grounding, enforce QUOTE/POLARITY/MATH/CITE_PARITY/
           UNANSWERED_SYNC/NOEVIDENCE/PLACEHOLDER/CONFLICTS checks, guard monotonic best
           checkpoint, and atomically write clean multi-line result.json, /app/answers.json,
           answers.md, evidence_check.json, and evidence-links.csv (5 atomic deliverables).
  check    [--work /app/work] [--out /app/output] [--result ...]
           Independently verify an existing result.json against index, enums, conflicts & contract.
"""

from __future__ import annotations

import sys

sys.dont_write_bytecode = True

import csv
import io
import json
import os
import pathlib
import re
import time
from typing import Any

SCRIPT_DIR = pathlib.Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from guardrails import (
    adapt_result_to_contract,
    canonical_num,
    claim_number_matches_bank,
    clear_checkpoint_marker,
    configure_stdio,
    extract_claim_numbers_zero_fp,
    extract_companion_text,
    ground_quote_fast_verbatim,
    ground_quote_in_paragraph,
    load_json_or_jsonl,
    read_json_strict,
    read_text_safe,
    safe_eval_expr,
    scan_placeholders,
    sha256_file,
    source_number_bank,
    validate_contract_file,
    write_early_checkpoint,
    write_json_atomic,
    write_text_atomic,
)

VERSION = "5.1.2"
CHUNK_CHARS = 6800
CHUNK_BYTES = 7200
SEG_CHARS = 5800
STDOUT_SAFE_CAP = 7100
STDOUT_SAFE_BYTES = 7400
BUDGET_SECONDS = 900
PACE_GATE_SECONDS = 420

ID_KEYS = ("paragraph_id", "para_id", "pid", "block_id", "anchor", "table_id", "figure_id", "caption_id", "footnote_id", "erratum_id", "id", "uid", "key")
TEXT_KEYS = ("text", "paragraph_text", "content", "paragraph", "body", "table_text", "raw", "markdown", "md", "value")
SEC_KEYS = ("section", "section_title", "heading", "section_name", "sec", "part", "chapter")
KIND_KEYS = ("kind", "type", "unit_type", "category", "role")
QID_KEYS = ("question_id", "qid", "id", "qa_id", "number", "no", "key")
QTEXT_KEYS = ("question", "question_zh", "question_text", "text", "prompt", "content", "query", "q", "问题", "body")
SUBQ_KEYS = ("sub_questions", "subquestions", "sub_question", "parts", "subparts", "subitems", "items")

QLIST_RE = re.compile(r"(question|问题|quer(?:y|ies)|qa_items|qa_list|items_to_answer)", re.I)
SKIP_KEYS_RE = re.compile(
    r"^(?:output_contract|result_schema|json_schema|output_schema|task_instruction|task_instructions|"
    r"instruction|instructions|evaluation|rubric|scoring|grading|reference[-_]?anchors?|anchors|"
    r"expected|answers?|whiteboard|license)$",
    re.I,
)
MANIFEST_RE = re.compile(r"(?:manifest|paragraph_ids|paragraph_list|para_list|paragraph_index|段落清单|段落)", re.I)
SKIP_FILE_RE = re.compile(r"(?:reference-anchors|anchors|whiteboard|expected|truth|rubric|grading|resources\.ya?ml|_key\.json|answer_key)", re.I)
COMPANION_TEXT_EXTS = {".json", ".jsonl", ".md", ".txt", ".csv", ".tsv"}
COMPANION_RICH_EXTS = {".pdf", ".docx", ".xml", ".html", ".htm", ".tex"}
PID_LINE_RE = re.compile(
    r"^\s*[\[【(]?([A-Za-z]{1,6}[-_.]?\d{1,5}[A-Za-z]?|\d{1,4}[-_.]?[A-Za-z]{1,4}\d{1,4}[a-z]?)[\]】)]?\s*[:：.\-|]\s*(.+)$"
)

STATUS_ENUM = ("answered", "partial", "insufficient_evidence", "input_error")
STATUS_ALIASES = {
    "answered": "answered", "complete": "answered", "completed": "answered", "success": "answered",
    "partial": "partial", "partially_answered": "partial", "incomplete": "partial",
    "insufficient_evidence": "insufficient_evidence", "not_reported": "insufficient_evidence",
    "unanswerable": "insufficient_evidence", "unable_to_judge": "insufficient_evidence",
    "input_error": "input_error", "error": "input_error", "failed": "input_error",
}
BASIS_TO_KIND = {
    "measured": "reported",
    "reported": "reported",
    "explicit": "reported",
    "原文报告": "reported",
    "author_interpretation": "reported",
    "author_claim": "reported",
    "cited_prior_work": "reported",
    "cited": "reported",
    "reader_inference": "inferred",
    "inferred": "inferred",
    "inference": "inferred",
    "calculation": "inferred",
    "derived": "inferred",
    "synthesized": "inferred",
    "推断": "inferred",
}

# Sentence splitter (preserves exact verbatim offsets on original text)
_SENT_END_RE = re.compile(r"""[.!?。！？]["')\]”’]*(?=\s|$)""")
_ABBREV_RE = re.compile(
    r"(?:\b(?:figs?|eqs?|refs?|secs?|tabs?|nos?|dr|prof|mr|mrs|ms|vs|cf|ca|approx|"
    r"etc|vol|pp?|resp|e\.g|i\.e|et al|w\.r\.t|ph\.d)|(?:[a-z]\.)+[a-z])\.$",
    re.IGNORECASE,
)
_CAPTION_PREFIX_RE = re.compile(
    r"^(?:table|tab\.?|fig\.?|figure|panel|scheme|equation|eq\.?|note|appendix|section|sec\.?)\s+[A-Za-z0-9().,\-]+\.$",
    re.IGNORECASE,
)

# High-risk watchlist regexes
_TABLE_ID_RE = re.compile(r"\b(?:Table|Tab\.?)\s*(S?\d+[A-Za-z]?)\b", re.I)
_TABLE_NOTE_EXPLICIT_RE = re.compile(
    r"(?:\b(?:table\s*notes?|footnotes?|note\s*:|notes\s*:|abbreviations?\s*:|"
    r"unless\s+otherwise\s+stated|superscript|asterisk)\b|\*\s*p\s*<|†|‡|表注|注[:：])",
    re.I,
)
_TABLE_NOTE_CUE_RE = re.compile(
    r"(?:\b(?:table\s*notes?|footnotes?|note\s*:|notes\s*:|abbreviations?\s*:|values?\s+are\s+mean|"
    r"data\s+are\s+(?:presented|expressed)|mean\s*[±+-]\s*(?:sd|sem)|error\s+bars?|n\s*=\s*\d+|"
    r"measured\s+at|determined\s+at|normalized\s+to|converted\s+using|unless\s+otherwise\s+stated|"
    r"superscript|asterisk)\b|\*\s*p\s*<|†|‡|表注|注[:：])",
    re.I,
)
_NARRATIVE_LEAD_RE = re.compile(
    r"^\s*(?:In\s+(?:this|Section|Table|Fig)|As\s+shown|We\s+|Our\s+|To\s+|Figure\s+|Fig\.\s+|Across\s+|Compared\s+|Latency\s+|Evaluation\s+|Experiments?\s+)",
    re.I,
)
_ERRATA_CUE_RE = re.compile(
    r"(?:\b(?:errat(?:um|a)|corrigend(?:um|a)|correction\s+(?:notice|note|to)|retract(?:ed|ion)|"
    r"addendum|revised\s+(?:value|table|entry)|misprint(?:ed)?|typographical\s+error|"
    r"originally\s+(?:printed|reported|stated)\s+as|should\s+read|corrected\s+(?:from|to)|"
    r"supersedes|instead\s+of\s+the\s+printed)\b|勘误|更正|勘正)",
    re.I,
)
_ERRATA_FALSE_CUE_RE = re.compile(
    r"\b(?:retraction\s+notices?|errat(?:um|a)\s+(?:and|or)\s+retraction(?:\s+notices?)?|retracted\s+(?:papers?|articles?|records?))"
    r"\s+(?:were|are)\s+(?:removed|excluded|filtered|discarded|dropped)\b",
    re.I,
)
_LIMIT_CUE_RE = re.compile(
    r"(?:\b(?:not\s+(?:measured|evaluated|tested|assessed|reported|determined|performed|conducted|recorded|included|available)|"
    r"unmeasured|untested|omitted|omits|did\s+not\s+(?:measure|test|evaluate|assess|report|include|perform|conduct)|"
    r"no\s+(?:independent|direct)?\s*(?:measurement|data|evidence|toxicity|leaching|control|ablation)|"
    r"beyond\s+the\s+scope|left\s+for\s+future\s+work|future\s+(?:work|studies)\s+(?:will|should)|"
    r"limitation(?:s)?|caveat(?:s)?|cannot\s+be\s+(?:concluded|attributed|established|inferred)|"
    r"does\s+not\s+establish\s+causality|confound(?:ed|ing))\b|未测|未评估|未报告|局限)",
    re.I,
)


def _default_input() -> str:
    return os.environ.get("LITQA_INPUT", "/input")


def _default_work() -> str:
    return os.environ.get("LITQA_WORK", "/app/work")


def _default_out() -> str:
    return os.environ.get("LITQA_OUT", "/app/output")


def _wpath(work: str, *parts: str) -> pathlib.Path:
    d = pathlib.Path(work) / "litqa"
    d.mkdir(parents=True, exist_ok=True)
    return d.joinpath(*parts)


def _elapsed_s(work: str) -> int:
    try:
        t0 = read_json_strict(_wpath(work, "t0.json"))["t0"]
        return max(0, int(time.time() - float(t0)))
    except Exception:
        return 0


def _count_work_state(work: str, idx: dict[str, Any] | None = None) -> dict[str, int]:
    wdir = _wpath(work)
    n_drafts = 0
    for pat in ("ans_*.json", "Q*.json", "q*.json"):
        n_drafts += len([p for p in wdir.glob(pat) if p.is_file()])
    n_q = len(idx["questions"]) if isinstance(idx, dict) and isinstance(idx.get("questions"), list) else 0
    n_body = sum(1 for u in (idx.get("paragraphs") or []) if u.get("role") != "references") if isinstance(idx, dict) else 0
    r_body = 0
    lp = wdir / "read_log.json"
    if lp.is_file() and isinstance(idx, dict):
        try:
            rset = set((read_json_strict(lp) or {}).get("read") or [])
            r_body = sum(1 for u in (idx.get("paragraphs") or []) if u.get("role") != "references" and u.get("id") in rset)
        except Exception:
            pass
    return {"drafts": n_drafts, "questions": n_q, "read": r_body, "body": n_body}


def _clock_line(work: str, idx: dict[str, Any] | None = None) -> str:
    el = _elapsed_s(work)
    rem = max(0, BUDGET_SECONDS - el)
    st = _count_work_state(work, idx)
    extra = f" | drafts={st['drafts']}/{st['questions']}" if st["questions"] else (f" | drafts={st['drafts']}" if st["drafts"] else "")
    alert = ""
    if el >= 720:
        alert = " !!! FINISH NOW (t>=720s): run final & deliver"
    elif el >= PACE_GATE_SECONDS and st["drafts"] == 0:
        alert = " !!! PACE ALERT: t>=420s with 0 drafts — write ans_1.json NOW"
    return f"[CLOCK] t={el}s/{BUDGET_SECONDS}s remaining={rem}s{extra}{alert}"


def _first_scalar(d: dict[str, Any], keys: tuple[str, ...]) -> str | None:
    for k in keys:
        v = d.get(k)
        if isinstance(v, (str, int)) and not isinstance(v, bool) and str(v).strip():
            return str(v).strip()
    return None


def _extract_unit_text(d: dict[str, Any]) -> str | None:
    txt: str | None = None
    for k in TEXT_KEYS:
        v = d.get(k)
        if isinstance(v, str) and v.strip():
            txt = v
            break
        if isinstance(v, list) and v and all(isinstance(x, str) for x in v):
            txt = "\n".join(v)
            break
    rows = d.get("rows") or d.get("cells") or d.get("table")
    if isinstance(rows, list) and rows and all(isinstance(r, list) for r in rows):
        tab = "\n".join(" | ".join(str(c) for c in r) for r in rows)
        txt = (txt + "\n" + tab) if (txt and tab not in txt) else (txt or tab)
    cap = d.get("caption")
    if isinstance(cap, str) and cap.strip() and (not txt or cap not in txt):
        txt = (cap + "\n" + txt) if txt else cap
    note = d.get("footnote") or d.get("note")
    if isinstance(note, str) and note.strip() and (not txt or note not in txt):
        txt = (txt + "\n" + note) if txt else note
    return txt


def _section_role(sec: str | None) -> str:
    segs = [x.strip() for x in re.split(r"\s*>\s*", sec or "") if x.strip()]
    if len(segs) > 1:
        r = _role_single(segs[0])
        return r if r != "body" else _role_single(segs[-1])
    return _role_single(sec or "")


def _role_single(sec: str) -> str:
    s = sec.lower()
    rules = (
        ("abstract", r"abstract|摘要|highlights"),
        ("references", r"^\s*references?\b|bibliograph|参考文献"),
        ("back_matter", r"acknowledg|funding|author\s+contribution|conflicts?\s+of\s+interest|competing|data\s+availab|associated\s+data|supplementary|supporting\s+information"),
        ("errata", r"errat|corrigend|correction|勘误|更正"),
        ("limitations", r"limitation|caveat|局限"),
        ("conclusion", r"conclusion|concluding|summary|结论"),
        ("discussion", r"discussion|讨论"),
        ("results", r"result|finding|evaluation|analysis|performance|experiment(?:al)?\s+result|结果"),
        ("methods", r"method|material|experiment|preparation|synthes|procedure|setup|model|dataset|protocol|characterization|方法|实验"),
        ("introduction", r"introduction|background|related\s+work|literature|引言|背景"),
    )
    for role, rx in rules:
        if re.search(rx, s):
            return role
    return "body"


def _split_spans(text: str) -> list[str]:
    """Split a paragraph into exact verbatim sentences/rows for compact refs (P12:1, P12:2-3)."""
    if not text:
        return []
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    # Table or multi-line structured block: preserve meaningful row lines (skip markdown separator bars)
    if len(lines) >= 2 and any("|" in ln or "\t" in ln for ln in lines):
        filtered = [ln for ln in lines if not re.fullmatch(r"[\s|:\-—–=*_•·]+", ln)]
        return filtered or lines
    spans: list[str] = []
    for block in lines:
        start = 0
        for m in _SENT_END_RE.finditer(block):
            cand = block[start : m.end()].strip()
            if not cand:
                continue
            if _ABBREV_RE.search(cand) or _CAPTION_PREFIX_RE.match(cand):
                continue
            spans.append(cand)
            start = m.end()
        tail = block[start:].strip()
        if tail:
            if spans and len(tail) < 12:
                spans[-1] = spans[-1] + " " + tail
            else:
                spans.append(tail)
    return spans or [text.strip()]


# ------------------------------------------------------------------ ingestion
def _find_case_file(inp: pathlib.Path, explicit_case: str | None) -> pathlib.Path | None:
    if explicit_case:
        p = pathlib.Path(explicit_case)
        return p if p.is_file() else None
    direct = inp / "case.json"
    if direct.is_file():
        return direct
    for cand in sorted(inp.rglob("*.json")):
        if SKIP_FILE_RE.search(cand.name):
            continue
        try:
            obj = load_json_or_jsonl(cand)
            if isinstance(obj, dict) and ("case_id" in obj or "questions" in obj):
                return cand
        except Exception:
            continue
    return None


def _split_question_parts(q_text: str) -> list[dict[str, str]]:
    s = str(q_text or "").strip()
    if not s:
        return [{"part": "a", "text": ""}]
    # Explicit numbered subparts like (1)...(2)... or ①...②... (never match 4-digit years like (2023))
    circ_map = {"①": "1", "②": "2", "③": "3", "④": "4", "⑤": "5", "⑥": "6", "⑦": "7", "⑧": "8", "⑨": "9", "⑩": "10"}
    enum_hits = [
        (m.group(1) or circ_map[m.group(2)])
        for m in re.finditer(r"[\(（]([1-9])[\)）]|([①②③④⑤⑥⑦⑧⑨⑩])", s)
    ]
    if len(enum_hits) >= 2 and "1" in enum_hits and "2" in enum_hits:
        enum_split = re.split(r"(?=(?:[\(（][1-9][\)）]|[①②③④⑤⑥⑦⑧⑨⑩]))", s)
        enum_pieces = [p.strip() for p in enum_split if p and p.strip()]
        if len(enum_pieces) >= 2 and all(len(re.sub(r"\W", "", p)) >= 4 for p in enum_pieces[1:]):
            # Merge leading preamble if first piece has no question punctuation and ends with colon or is short
            if len(enum_pieces) >= 3 and not re.search(r"[？?；;。]", enum_pieces[0]) and (
                enum_pieces[0].rstrip().endswith((":", "：")) or len(enum_pieces[0]) < 45
            ):
                enum_pieces[1] = enum_pieces[0] + " " + enum_pieces[1]
                enum_pieces = enum_pieces[1:]
            return [{"part": chr(97 + i), "text": t} for i, t in enumerate(enum_pieces)]

    pieces = [p.strip() for p in re.split(r"(?<=[？?；;])\s*", s) if p and p.strip()]
    merged: list[str] = []
    for p in pieces:
        if merged and len(re.sub(r"\W", "", p)) < 6:
            merged[-1] += p
        else:
            merged.append(p)
    if not merged:
        merged = [s]
    return [{"part": chr(97 + i), "text": t} for i, t in enumerate(merged)]


def _extract_questions(case_obj: dict[str, Any]) -> tuple[list[dict[str, Any]], str | None]:
    found: list[tuple[str, list[dict[str, Any]]]] = []

    def _norm_item(i: int, it: Any) -> dict[str, Any] | None:
        if isinstance(it, str) and it.strip():
            return {"question_id": f"Q{i + 1}", "question": it.strip(), "_id_synth": True}
        if isinstance(it, dict):
            qid = _first_scalar(it, QID_KEYS)
            qt = _first_scalar(it, QTEXT_KEYS)
            if not qt:
                return None
            q: dict[str, Any] = {"question_id": qid or f"Q{i + 1}", "question": qt}
            if not qid:
                q["_id_synth"] = True
            for sk in SUBQ_KEYS:
                sv = it.get(sk)
                if isinstance(sv, list) and sv:
                    subs = []
                    for j, sub in enumerate(sv):
                        if isinstance(sub, str) and sub.strip():
                            subs.append({"part": chr(97 + j), "text": sub.strip()})
                        elif isinstance(sub, dict):
                            pt = _first_scalar(sub, ("part", "id", "sub_id", "label")) or chr(97 + j)
                            stxt = _first_scalar(sub, QTEXT_KEYS) or json.dumps(sub, ensure_ascii=False)
                            subs.append({"part": pt, "text": stxt})
                    if subs:
                        q["sub_questions"] = subs
                        break
            return q
        return None

    def _walk(o: Any, path: str) -> None:
        if isinstance(o, dict):
            for k, v in o.items():
                ks = str(k)
                if SKIP_KEYS_RE.match(ks):
                    continue
                if QLIST_RE.search(ks) and isinstance(v, list) and v:
                    qs = [_norm_item(i, it) for i, it in enumerate(v)]
                    qs = [x for x in qs if x]
                    if qs:
                        found.append((f"{path}.{ks}", qs))
                        continue
                if QLIST_RE.search(ks) and isinstance(v, str) and len(v.strip()) > 4 and not found:
                    found.append((f"{path}.{ks}", [{"question_id": "Q1", "question": v.strip(), "_id_synth": True}]))
                    continue
                if isinstance(v, (dict, list)):
                    _walk(v, f"{path}.{ks}")
        elif isinstance(o, list):
            for i, v in enumerate(o):
                _walk(v, f"{path}[{i}]")

    _walk(case_obj, "")
    if not found:
        return [], None
    found.sort(key=lambda x: -len(x[1]))
    qs = found[0][1]
    for q in qs:
        q["parts"] = q.get("sub_questions") or _split_question_parts(q["question"])
    return qs, found[0][0]


def _units_from_obj(obj: Any, src_name: str) -> list[dict[str, Any]]:
    units: list[dict[str, Any]] = []

    def _walk(o: Any, path: str, sec: str | None) -> None:
        if isinstance(o, dict):
            # Dict mapping id -> paragraph text
            if (
                o
                and all(isinstance(v, str) for v in o.values())
                and len(o) >= 3
                and sum(1 for k in o if re.search(r"\d", str(k))) >= 0.75 * len(o)
                and sum(len(v) for v in o.values()) > 160
            ):
                for k, v in o.items():
                    if v.strip():
                        units.append({"id": str(k).strip(), "text": v.strip(), "kind": "paragraph", "section": sec, "src": src_name})
                return

            txt = _extract_unit_text(o)
            has_child_list = any(isinstance(v, list) and v and isinstance(v[0], dict) for v in o.values())
            if txt and not has_child_list and (_first_scalar(o, ID_KEYS) or len(txt) > 30):
                uid = _first_scalar(o, ID_KEYS) or path
                units.append({
                    "id": uid,
                    "text": txt.strip(),
                    "kind": (_first_scalar(o, KIND_KEYS) or "paragraph").lower(),
                    "section": _first_scalar(o, SEC_KEYS) or sec,
                    "src": src_name,
                    "_id_synth": _first_scalar(o, ID_KEYS) is None,
                })
                return

            title = _first_scalar(o, ("title", "heading", "name", "section_title", "section"))
            new_sec = title if (title and has_child_list and len(title) < 160) else sec
            for k, v in o.items():
                ks = str(k)
                if SKIP_KEYS_RE.match(ks) or QLIST_RE.search(ks) or MANIFEST_RE.search(ks) or ks in ("source", "metadata", "meta"):
                    continue
                if isinstance(v, (dict, list)):
                    child_sec = new_sec
                    if ks.lower() in ("abstract", "tables", "figures", "captions", "footnotes", "errata", "corrections", "references", "appendices"):
                        child_sec = child_sec or ks.capitalize()
                    _walk(v, f"{path}.{ks}" if path else ks, child_sec)
        elif isinstance(o, list):
            if o and all(isinstance(x, str) for x in o) and sum(len(x) for x in o) > 200:
                for i, x in enumerate(o):
                    if x.strip():
                        units.append({"id": f"{path}[{i}]", "text": x.strip(), "kind": "paragraph", "section": sec, "src": src_name, "_id_synth": True})
                return
            for i, v in enumerate(o):
                _walk(v, f"{path}[{i}]", sec)

    _walk(obj, "", None)
    return units


def _units_from_text(text: str, src_name: str) -> list[dict[str, Any]]:
    units: list[dict[str, Any]] = []
    cur: dict[str, Any] | None = None
    sec: str | None = None
    for raw_line in text.replace("\r\n", "\n").replace("\r", "\n").splitlines():
        h = re.match(r"^\s*#{1,6}\s+(.+)$", raw_line)
        if h:
            sec = h.group(1).strip()
            cur = None
            continue
        m = PID_LINE_RE.match(raw_line)
        if m and re.search(r"\d", m.group(1)) and re.search(r"[A-Za-z]", m.group(1)):
            cur = {"id": m.group(1).strip(), "text": m.group(2).strip(), "kind": "paragraph", "section": sec, "src": src_name}
            units.append(cur)
        elif cur is not None and raw_line.strip():
            cur["text"] += "\n" + raw_line.strip()
        elif not raw_line.strip():
            cur = None
    if units:
        return units
    blocks = re.split(r"\n\s*\n", text.replace("\r\n", "\n").replace("\r", "\n"))
    ln = 1
    for b in blocks:
        st = b.strip()
        if len(st) >= 8:
            units.append({"id": f"L{ln}", "text": st, "kind": "paragraph", "section": None, "src": src_name, "_id_synth": True})
        ln += b.count("\n") + 2
    return units


def _extract_manifest_ids(case_obj: dict[str, Any]) -> list[str]:
    ids: list[str] = []

    def _walk(o: Any, under: bool) -> None:
        if isinstance(o, dict):
            for k, v in o.items():
                ks = str(k)
                if SKIP_KEYS_RE.match(ks) or QLIST_RE.search(ks):
                    continue
                _walk(v, under or bool(MANIFEST_RE.search(ks)))
        elif isinstance(o, list):
            for v in o:
                if under and isinstance(v, str) and 1 <= len(v.strip()) < 48:
                    ids.append(v.strip())
                elif under and isinstance(v, dict):
                    i = _first_scalar(v, ID_KEYS)
                    if i:
                        ids.append(i)
                else:
                    _walk(v, under)

    _walk(case_obj, False)
    # Deduplicate preserving order
    seen: set[str] = set()
    out: list[str] = []
    for x in ids:
        if x not in seen:
            seen.add(x)
            out.append(x)
    return out


def _find_referenced_files(case_obj: dict[str, Any], inp: pathlib.Path) -> tuple[list[pathlib.Path], list[str]]:
    found: list[pathlib.Path] = []
    missing: list[str] = []
    seen: set[str] = set()

    def _walk(o: Any) -> None:
        if isinstance(o, dict):
            for k, v in o.items():
                if str(k) in ("output_contract", "result_schema", "output_schema", "output_path", "result_path"):
                    continue
                _walk(v)
        elif isinstance(o, list):
            for v in o:
                _walk(v)
        elif isinstance(o, str) and len(o) < 300 and re.search(r"\.(?:json|jsonl|md|txt|csv|tsv|xml|html|htm|tex|docx|pdf)$", o, re.I):
            if o.startswith(("/app/", "/output/", "/tmp/")):
                return
            for cand in (pathlib.Path(o), inp / o, inp / o.lstrip("/")):
                if cand.is_file():
                    rp = cand.resolve()
                    if str(rp) not in seen:
                        seen.add(str(rp))
                        found.append(rp)
                    return
            if o not in missing:
                missing.append(o)

    _walk(case_obj)
    return found, missing


# ------------------------------------------------------------------ 5 core + 3 silent radars watchlist
def _detect_orphan_numbers(paras: list[dict[str, Any]]) -> list[str]:
    body_nums: set[str] = set()
    for u in paras:
        if u["role"] not in ("abstract", "conclusion", "references"):
            body_nums.update(source_number_bank(u["text"]))
    if not body_nums:
        return []
    findings: list[str] = []
    for u in paras:
        if u["role"] not in ("abstract", "conclusion"):
            continue
        txt = u["text"]
        for m in re.finditer(r"(?<![A-Za-z0-9_.])[-−+]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?(?![A-Za-z0-9_.])", txt):
            raw = m.group(0)
            if re.fullmatch(r"\d{1,2}", raw) or re.fullmatch(r"(?:19|20)\d{2}", raw):
                continue
            cn = canonical_num(raw)
            if cn not in body_nums and cn.lstrip("-") not in body_nums:
                ctx = txt[max(0, m.start() - 36) : min(len(txt), m.end() + 28)].replace("\n", " ")
                findings.append(f"{u['id']}({raw}): ...{ctx}...")
    return findings[:10]


def _detect_table_sanity(paras: list[dict[str, Any]]) -> list[str]:
    findings: list[str] = []
    for u in paras:
        lines = [ln for ln in u["text"].splitlines() if "|" in ln]
        if len(lines) < 2:
            continue
        # Skip markdown separator rows (--- | ---)
        data_lines = [ln for ln in lines if not re.fullmatch(r"[\s|:\-]+", ln)]
        if len(data_lines) < 2:
            continue
        head = [c.strip().lower() for c in data_lines[0].strip("|").split("|")]

        def _col(rx: str) -> int | None:
            for idx, h in enumerate(head):
                if re.search(rx, h):
                    return idx
            return None

        ip, ir, i_f = _col(r"\bprecision\b|\bppv\b"), _col(r"\brecall\b|\bsensitivity\b|\btpr\b"), _col(r"\bf1\b|f-?score|f-?measure")
        if None not in (ip, ir, i_f):
            for ln in data_lines[1:]:
                cells = [c.strip() for c in ln.strip("|").split("|")]
                off = len(head) - len(cells)

                def _val(i: int) -> float | None:
                    j = i - off
                    if j < 0 or j >= len(cells):
                        return None
                    m = re.match(r"[-+]?\d*\.?\d+", cells[j].replace("\u2212", "-"))
                    return float(m.group(0)) if m else None

                p_v, r_v, f_v = _val(ip), _val(ir), _val(i_f)
                if None in (p_v, r_v, f_v):
                    continue
                lo, hi = min(p_v, r_v), max(p_v, r_v)
                harm = (2 * p_v * r_v / (p_v + r_v)) if (p_v + r_v) > 0 else 0.0
                scale_tol = 0.25 if max(p_v, r_v, f_v) > 1.5 else 0.005
                harm_tol = 0.5 if max(p_v, r_v, f_v) > 1.5 else 0.015
                if f_v > hi + scale_tol or f_v < lo - scale_tol or abs(f_v - harm) > harm_tol:
                    label = cells[0] if (off <= 0 and cells) else ln[:36]
                    findings.append(
                        f"{u['id']}: row '{label}' P={p_v}, R={r_v}, stated F1={f_v} (harmonic mean={harm:.4g})"
                    )
    return findings[:8]


_THIRD_PARTY_FINDING_PROSE_RE = re.compile(
    r"(?:\bet\s+al\.?\s*(?:\(\d{4}\)|\[\d+(?:\s*[-,–]\s*\d+)*\])?\s*(?:reported|found|showed|observed|demonstrated|obtained|measured|achieved|proposed|suggested|noted|concluded)\b|"
    r"\b(?:previous|prior|earlier|other)\s+(?:stud(?:y|ies)|work|reports?|authors?)\s+(?:have\s+)?(?:reported|found|showed|observed|demonstrated|obtained|measured|achieved|suggested)\b|"
    r"\baccording\s+to\s+[A-Z][a-z]+|"
    r"\[\d+(?:\s*[-,–]\s*\d+)*\]\s*(?:reported|found|showed|demonstrated|observed))",
    re.I,
)
_COMPARE_BASELINE_CITE_RE = re.compile(
    r"\b(?:compared\s+(?:to|with)|versus|vs\.?|outperform(?:ed|s|ing)?|superior\s+to|faster\s+than|"
    r"lower\s+than|higher\s+than|relative\s+to|against)\b.{0,50}\bet\s+al\.?",
    re.I,
)
_TABLE_FOOTNOTE_HEAD_RE = re.compile(r"^\s*(?:Table|Tab\.?|Fig\.?|Figure)\s*[A-Za-z0-9.]*\s*(?:Footnote|Note)s?\s*:", re.I)
_SELF_STUDY_CUE_RE = re.compile(
    r"\b(?:we\s+(?:measured|found|observed|tested|synthesized|fabricated|obtained|achieved|evaluated|report)|"
    r"our\s+(?:results?|measurements?|experiments?|study|device|catalyst|model|method)|"
    r"in\s+this\s+(?:study|work|paper)|here\s+we)\b",
    re.I,
)
_ZH_SPECULATION_CUE_RE = re.compile(r"(?:作者(?:认为|推测|推断|猜测|解释称|归因于)|可能源于|归因于)")
_LOST_EQ_RE = re.compile(
    r"(?:(?:Eq(?:uation)?\.?|Formula)\s*\(?\d+\)?\s*[:=]\s*$|\[(?:equation|formula)\s+(?:omitted|missing|unavailable)\]|\?\?\?\s*=\s*\?\?\?)",
    re.I | re.M,
)
_NEG_RATIONALE_RE = re.compile(
    r"\b(?:not\s+detected|undetected|below\s+(?:the\s+)?(?:limit\s+of\s+)?(?:detection|quantification)|"
    r"(?:blank|negative|vehicle|sham)\s+control.{0,40}(?:no\s+|zero|unchanged|undetect)|"
    r"(?:omitted|not\s+shown|not\s+reported|excluded)\s+(?:because|due\s+to|owing\s+to|since|as\s+(?:it|they|the)))\b",
    re.I,
)
_STAT_GROUP_CELL_RE = re.compile(r"(?:^|\|)\s*\d+(?:\.\d+)?(?:\s*[±+-]\s*\d+(?:\.\d+)?)?\s*([a-g]{1,3})\s*(?=\||$)", re.M)
_REV_INTERVAL_RE = re.compile(
    r"(?:95%\s*CI|(?<![A-Za-z])CI|range)\s*[:=]?\s*[\[\(]?\s*(-?\d+(?:\.\d+)?)\s*(?:to|,|–|—)\s*(-?\d+(?:\.\d+)?)\s*[\]\)]?",
    re.I,
)
_DF_RE = re.compile(r"\bF\s*\(\s*(\d+)\s*,\s*(\d+)\s*\)")
_TOTAL_N_RE = re.compile(r"(?<![A-Za-z])N\s*=\s*(\d{2,6})\b")
_UNIT_FAMILIES: tuple[tuple[str, tuple[tuple[str, re.Pattern[str]], ...]], ...] = (
    ("mass", (
        ("kg", re.compile(r"\b\d+(?:\.\d+)?\s*kg\b")),
        ("g", re.compile(r"\b\d+(?:\.\d+)?\s*g(?:/|\b)")),
        ("mg", re.compile(r"\b\d+(?:\.\d+)?\s*mg(?:/|\b)")),
        ("µg", re.compile(r"\b\d+(?:\.\d+)?\s*(?:µg|μg|ug)(?:/|\b)")),
        ("ng", re.compile(r"\b\d+(?:\.\d+)?\s*ng(?:/|\b)")),
    )),
    ("molar", (
        ("mM", re.compile(r"\b\d+(?:\.\d+)?\s*mM\b")),
        ("µM", re.compile(r"\b\d+(?:\.\d+)?\s*(?:µM|μM|uM)\b")),
        ("nM", re.compile(r"\b\d+(?:\.\d+)?\s*nM\b")),
    )),
)


def _detect_lost_equations(paras: list[dict[str, Any]]) -> list[str]:
    lost_eq: list[str] = []
    for u in paras:
        if u["role"] != "references" and _LOST_EQ_RE.search(u["text"]):
            lost_eq.append(f"{u['id']}: truncated or missing equation text — do not invent formula")
    return lost_eq[:6]


def _detect_neg_rationale(paras: list[dict[str, Any]]) -> list[str]:
    pids: list[str] = []
    for u in paras:
        if u["role"] != "references" and _NEG_RATIONALE_RE.search(u["text"]):
            pids.append(u["id"])
    return pids[:6]


def _detect_stat_groups_and_scales(paras: list[dict[str, Any]]) -> list[str]:
    notes: list[str] = []
    for u in paras:
        if u["role"] == "references":
            continue
        txt = u["text"]
        if txt.count("|") >= 4 and "\n" in txt:
            letters = {m.group(1) for m in _STAT_GROUP_CELL_RE.finditer(txt)}
            if len(letters) >= 2 and sum(1 for _ in _STAT_GROUP_CELL_RE.finditer(txt)) >= 3:
                notes.append(f"{u['id']}: lettered stat-group superscripts ({','.join(sorted(letters)[:4])}) — read ALL pairwise contrasts across every column")
    body_blob = "\n".join(u["text"] for u in paras if u["role"] != "references")
    for fam, units in _UNIT_FAMILIES:
        present = [name for name, rx in units if rx.search(body_blob)]
        # Flag only multi-order pairs spanning >= 10^3x (especially mg+ng, µg+ng, mg+µg, mM+nM, µM+nM)
        if len(present) >= 2 and any(
            (a in present and b in present)
            for a, b in (("mg", "ng"), ("mg", "µg"), ("µg", "ng"), ("kg", "mg"), ("mM", "nM"), ("µM", "nM"))
        ):
            notes.append(f"multi-order {fam} units ({'/'.join(present)}) — compute scale conversions via python3 -c")
    return notes[:4]


def _detect_bounds_and_df(paras: list[dict[str, Any]]) -> list[str]:
    findings: list[str] = []
    max_n: tuple[int, str] | None = None
    df_hits: list[tuple[str, int, int]] = []
    for u in paras:
        if u["role"] == "references":
            continue
        txt = u["text"].replace("\u2212", "-")
        for m in _REV_INTERVAL_RE.finditer(txt):
            lo, hi = float(m.group(1)), float(m.group(2))
            if lo > hi + 1e-9:
                findings.append(f"{u['id']}: reversed CI/range [{m.group(1)}, {m.group(2)}] (check dropped sign/typo)")
        for m in _TOTAL_N_RE.finditer(txt):
            nv = int(m.group(1))
            if max_n is None or nv > max_n[0]:
                max_n = (nv, u["id"])
        for m in _DF_RE.finditer(txt):
            df_hits.append((u["id"], int(m.group(1)), int(m.group(2))))
    if max_n and df_hits:
        for pid, d1, d2 in df_hits:
            if d2 > max_n[0] + 1:
                findings.append(f"{pid}: F({d1},{d2}) exceeds max stated N={max_n[0]} ({max_n[1]}) — check unit-of-analysis/N conflict")
                break
    return findings[:4]


def _detect_watchlist(paras: list[dict[str, Any]]) -> dict[str, Any]:
    tables: dict[str, str] = {}  # table_num -> pid
    table_pids: list[str] = []
    fig_pids: list[str] = []
    table_note_links: dict[str, list[str]] = {}
    errata_pids: list[str] = []
    limitation_pids: list[str] = []

    for idx, u in enumerate(paras):
        if u["role"] == "references":
            continue
        pid = u["id"]
        txt = u["text"]
        kind = (u.get("kind") or "").lower()
        is_note_head = (kind in ("footnote", "note")) or bool(
            re.match(r"^\s*(?:Table|Tab\.?)\s*S?\d+[A-Za-z]?\s*(?:note|notes|footnote)s?\b", txt, re.I)
        )
        is_tab = (not is_note_head) and (
            ("tab" in kind)
            or (txt.count("|") >= 2 and "\n" in txt)
            or bool(re.match(r"^\s*(?:Table|Tab\.?)\s*S?\d+[A-Za-z]?\s*[.:：]", txt, re.I))
        )
        is_fig = (not is_note_head) and (
            ("fig" in kind)
            or bool(re.match(r"^\s*(?:Fig\.?|Figure)\s*S?\d+[A-Za-z]?\s*[.:：]", txt, re.I))
        )
        if is_tab:
            table_pids.append(pid)
            m = _TABLE_ID_RE.search(txt[:200])
            if m:
                tables.setdefault(m.group(1).lower(), pid)
        if is_fig:
            fig_pids.append(pid)
        errata_clean = _ERRATA_FALSE_CUE_RE.sub(" ", txt)
        if u["role"] == "errata" or _ERRATA_CUE_RE.search(errata_clean):
            errata_pids.append(pid)
        if u["role"] == "limitations" or _LIMIT_CUE_RE.search(txt):
            limitation_pids.append(pid)

    # Strictly scoped Table N <-> Footnote/Note pairing (prevents cross-bleed & narrative false links)
    for idx, u in enumerate(paras):
        if u["role"] == "references":
            continue
        pid = u["id"]
        txt = u["text"]
        kind_u = (u.get("kind") or "").lower()
        sec_u = (u.get("section") or "").lower()
        is_note_meta = (kind_u in ("footnote", "note")) or ("footnote" in sec_u) or ("note" in sec_u)
        if pid in table_pids:
            # Check immediately following paragraph(s) only when they look like notes/footnotes, not narrative prose
            own_m = _TABLE_ID_RE.search(txt[:200])
            own_num = own_m.group(1).lower() if own_m else None
            for offset, nxt in enumerate(paras[idx + 1 : idx + 3]):
                if nxt["role"] == "references" or nxt["id"] in table_pids:
                    break
                nxt_txt = nxt["text"]
                nxt_kind = (nxt.get("kind") or "").lower()
                nxt_sec = (nxt.get("section") or "").lower()
                nxt_meta = (nxt_kind in ("footnote", "note")) or ("footnote" in nxt_sec) or ("note" in nxt_sec)
                nxt_m = _TABLE_ID_RE.search(nxt_txt[:160])
                nxt_num = nxt_m.group(1).lower() if nxt_m else None
                if nxt_num and own_num and nxt_num != own_num:
                    break
                is_adj_note = (
                    nxt_meta
                    or bool(_TABLE_NOTE_EXPLICIT_RE.search(nxt_txt))
                    or (
                        offset == 0
                        and len(nxt_txt) < 900
                        and not _NARRATIVE_LEAD_RE.match(nxt_txt)
                        and bool(_TABLE_NOTE_CUE_RE.search(nxt_txt))
                    )
                )
                if is_adj_note:
                    table_note_links.setdefault(pid, [])
                    if nxt["id"] not in table_note_links[pid]:
                        table_note_links[pid].append(nxt["id"])
                else:
                    break
        elif is_note_meta or _TABLE_NOTE_EXPLICIT_RE.search(txt[:260]):
            ref_m = _TABLE_ID_RE.search(txt[:220])
            if ref_m and ref_m.group(1).lower() in tables:
                tpid = tables[ref_m.group(1).lower()]
                if tpid != pid:
                    table_note_links.setdefault(tpid, [])
                    if pid not in table_note_links[tpid]:
                        table_note_links[tpid].append(pid)

    return {
        "tables": table_pids,
        "table_map": tables,
        "figures": fig_pids,
        "table_note_links": table_note_links,
        "errata_pids": errata_pids[:8],
        "limitation_pids": limitation_pids[:10],
        "orphan_numbers": _detect_orphan_numbers(paras),
        "table_sanity": _detect_table_sanity(paras),
        "lost_equations": _detect_lost_equations(paras),
        "neg_rationale_pids": _detect_neg_rationale(paras),
        "stat_groups_scales": _detect_stat_groups_and_scales(paras),
        "bounds_and_df": _detect_bounds_and_df(paras),
    }


def _fmt_unit(u: dict[str, Any], seg: int = 1, show_sents: bool = False) -> str:
    tag = u["id"]
    k = u.get("kind") or ""
    if k and k not in ("paragraph", "para"):
        tag += f" {k}"
    if show_sents:
        spans = u.get("spans") or _split_spans(u["text"])
        lines = [f"[{tag}] ({len(spans)} spans)"]
        for i, sp in enumerate(spans, 1):
            lines.append(f"  [{u['id']}:{i}] {sp}")
        return "\n".join(lines) + "\n"
    t = u["text"]
    nseg = max(1, (len(t) + SEG_CHARS - 1) // SEG_CHARS)
    if nseg > 1:
        body = t[(seg - 1) * SEG_CHARS : seg * SEG_CHARS]
        more = f" [segment {seg}/{nseg}; next: litqa.py show {u['id']}@{seg + 1}]" if seg < nseg else f" [segment {seg}/{nseg}]"
        return f"[{tag}] {body}{more}\n"
    return f"[{tag}] {t}\n"


def _smart_regex(pat: str) -> re.Pattern[str]:
    stripped = re.sub(r"\\[A-Za-z]", "", pat)
    flags = 0 if re.search(r"[A-Z]", stripped) else re.IGNORECASE
    return re.compile(pat, flags)


def _log_activity(work: str, ids: list[str] | None = None, search: dict[str, Any] | None = None) -> None:
    p = _wpath(work, "read_log.json")
    try:
        log = read_json_strict(p) if p.is_file() else {"read": [], "searches": []}
    except Exception:
        log = {"read": [], "searches": []}
    if ids:
        seen = set(log.get("read") or [])
        for x in ids:
            if x not in seen:
                seen.add(x)
                log["read"].append(x)
    if search:
        log.setdefault("searches", []).append(search)
    write_json_atomic(p, log, indent=1)


def _need_index(work: str) -> dict[str, Any]:
    p = _wpath(work, "index.json")
    if not p.is_file():
        sys.exit("ERROR: no index found; run `litqa.py prep` first")
    return read_json_strict(p)


# ------------------------------------------------------------------ cmd: prep
def cmd_prep(args: list[str]) -> int:
    inp_str, case_override, work_str, out_str = _default_input(), None, _default_work(), _default_out()
    i = 0
    while i < len(args):
        a = args[i]
        if a == "--input" and i + 1 < len(args):
            inp_str = args[i + 1]; i += 2
        elif a == "--case" and i + 1 < len(args):
            case_override = args[i + 1]; i += 2
        elif a == "--work" and i + 1 < len(args):
            work_str = args[i + 1]; i += 2
        elif a in ("--out", "--output") and i + 1 < len(args):
            out_str = args[i + 1]; i += 2
        else:
            i += 1

    inp = pathlib.Path(inp_str)
    out = pathlib.Path(out_str)
    out.mkdir(parents=True, exist_ok=True)
    write_json_atomic(_wpath(work_str, "t0.json"), {"t0": time.time()}, indent=1)

    warnings: list[str] = []
    unreadable_files: list[dict[str, Any]] = []
    case_path = _find_case_file(inp, case_override)
    case_obj: dict[str, Any] = {}
    if not case_path:
        warnings.append(f"input_error: no case.json found under {inp}")
    else:
        try:
            loaded = load_json_or_jsonl(case_path)
            if isinstance(loaded, dict):
                case_obj = loaded
            else:
                warnings.append("input_error: case.json root is not a JSON object")
                case_obj = {"_raw": loaded}
        except Exception as exc:
            warnings.append(f"input_error: case.json unreadable ({type(exc).__name__}: {exc})")

    src = case_obj.get("source") if isinstance(case_obj.get("source"), dict) else {}
    paper_node = case_obj.get("paper") if isinstance(case_obj.get("paper"), dict) else {}
    case_id = case_obj.get("case_id") if "case_id" in case_obj else (case_path.parent.name if case_path else "UNKNOWN")
    questions, qpath = _extract_questions(case_obj) if case_obj else ([], None)
    if not questions:
        warnings.append("input_error: no questions found in case.json")

    units: list[dict[str, Any]] = _units_from_obj(case_obj, case_path.name if case_path else "case.json") if case_obj else []

    ref_files, missing_refs = _find_referenced_files(case_obj, inp) if case_obj else ([], [])
    for mr in missing_refs:
        warnings.append(f"input_gap: referenced material file is missing: {mr}")

    siblings: list[pathlib.Path] = []
    if inp.is_dir():
        case_res = case_path.resolve() if case_path else None
        ref_set = {f.resolve() for f in ref_files}
        for p in sorted(inp.rglob("*")):
            if not p.is_file():
                continue
            rp = p.resolve()
            if case_res and rp == case_res:
                continue
            if rp in ref_set:
                continue
            if p.name.lower() in ("task.md", "readme.md", "case.json") or SKIP_FILE_RE.search(p.name):
                continue
            if p.suffix.lower() in COMPANION_TEXT_EXTS | COMPANION_RICH_EXTS:
                siblings.append(rp)

    loaded_files: list[str] = []
    file_meta: dict[str, str] = {}
    manifest_pre = _extract_manifest_ids(case_obj) if case_obj else []
    inline_ids_pre = {str(u["id"]).strip() for u in units}
    manifest_incomplete = bool(manifest_pre and any(mid not in inline_ids_pre for mid in manifest_pre))
    targets = list(ref_files) + (siblings if (len(units) < 5 or manifest_incomplete) else [])
    for fp in targets:
        try:
            rel = fp.relative_to(inp.resolve()).as_posix()
        except Exception:
            rel = fp.name
        ext = fp.suffix.lower()
        size = fp.stat().st_size
        if size == 0:
            unreadable_files.append({"source_rel": rel, "ext": ext, "bytes": 0, "issue": "empty_file"})
            warnings.append(f"input_error: companion file {rel} is empty")
            continue
        try:
            if ext in (".json", ".jsonl"):
                raw_b = fp.read_bytes()
                if b"\x00" in raw_b[:4096]:
                    raise ValueError("binary_null_bytes")
                obj = load_json_or_jsonl(fp)
                # Never merge an unrelated case file with a different case_id
                if isinstance(obj, dict) and "case_id" in obj and "case_id" in case_obj and obj["case_id"] != case_obj["case_id"]:
                    continue
                u = _units_from_obj(obj, rel)
                if isinstance(obj, dict):
                    for mk in ("paper_id", "material_version", "case_input_version", "version", "title", "doi"):
                        if isinstance(obj.get(mk), str) and obj[mk].strip():
                            file_meta.setdefault(mk, obj[mk].strip())
                    if not questions:
                        qs2, qp2 = _extract_questions(obj)
                        if qs2:
                            questions, qpath = qs2, f"{rel}:{qp2}"
            elif ext in COMPANION_TEXT_EXTS:
                raw_b = fp.read_bytes()
                if b"\x00" in raw_b[:4096]:
                    raise ValueError("binary_null_bytes")
                u = _units_from_text(read_text_safe(fp), rel)
            else:
                txt, err = extract_companion_text(fp)
                if err or not txt.strip():
                    unreadable_files.append({"source_rel": rel, "ext": ext, "bytes": size, "sha256": sha256_file(fp), "issue": err or "empty_extracted_text"})
                    warnings.append(f"input_error: companion file {rel} unreadable ({err or 'empty'})")
                    continue
                u = _units_from_text(txt, rel)
            if u:
                units.extend(u)
                loaded_files.append(rel)
        except Exception as exc:
            unreadable_files.append({"source_rel": rel, "ext": ext, "bytes": size, "issue": f"{type(exc).__name__}: {exc}"})
            warnings.append(f"input_error: companion file {rel} unreadable ({type(exc).__name__})")

    # Deduplicate paragraph IDs preserving first appearance
    seen_ids: set[str] = set()
    paras: list[dict[str, Any]] = []
    for u in units:
        pid = str(u["id"]).strip()
        if not pid or pid in seen_ids:
            continue
        seen_ids.add(pid)
        cleaned_lines = [re.sub(r"[ \t]+", " ", ln).strip() for ln in str(u["text"]).splitlines()]
        clean_text = "\n".join(ln for ln in cleaned_lines if ln).strip()
        if not clean_text:
            continue
        u["id"] = pid
        u["text"] = clean_text
        u["role"] = _section_role(u.get("section") or ("References" if "ref" in (u.get("kind") or "") else ""))
        if "ref" in (u.get("kind") or ""):
            u["role"] = "references"
        u["spans"] = _split_spans(clean_text)
        paras.append(u)

    if paras and all(u.get("_id_synth") for u in paras):
        warnings.append("paragraph_ids_synthesized: input lacked explicit paragraph IDs")

    manifest = _extract_manifest_ids(case_obj) if case_obj else []
    missing_manifest = [mid for mid in manifest if mid not in seen_ids]
    if manifest and missing_manifest:
        preview = ", ".join(missing_manifest[:15]) + (" ..." if len(missing_manifest) > 15 else "")
        warnings.append(f"input_gap: {len(missing_manifest)}/{len(manifest)} manifest paragraph IDs missing from material: {preview}")

    if not paras:
        warnings.append("input_error: no paragraph text found in material")

    paper_id = (
        case_obj.get("paper_id")
        or src.get("paper_id")
        or paper_node.get("paper_id")
        or file_meta.get("paper_id")
        or f"{case_id}-PAPER"
    )
    material_version = (
        case_obj.get("material_version")
        or case_obj.get("case_input_version")
        or src.get("material_version")
        or paper_node.get("material_version")
        or file_meta.get("material_version")
        or file_meta.get("case_input_version")
        or case_obj.get("version")
        or file_meta.get("version")
        or "unknown"
    )

    # Build <=CHUNK_CHARS / <=CHUNK_BYTES reading chunks (references excluded from sequential reading)
    body = [u for u in paras if u["role"] != "references"]
    refs = [u for u in paras if u["role"] == "references"]
    chunks: list[list[str]] = []
    cur_chunk: list[str] = []
    cur_chars = 0
    cur_bytes = 0
    for u in body:
        formatted = _fmt_unit(u)
        f_chars = len(formatted)
        f_bytes = len(formatted.encode("utf-8"))
        if cur_chunk and (cur_chars + f_chars > CHUNK_CHARS or cur_bytes + f_bytes > CHUNK_BYTES):
            chunks.append(cur_chunk)
            cur_chunk, cur_chars, cur_bytes = [], 0, 0
        cur_chunk.append(u["id"])
        cur_chars += f_chars
        cur_bytes += f_bytes
    if cur_chunk:
        chunks.append(cur_chunk)

    mat_files: list[str] = []
    if case_path and inline_ids_pre:
        mat_files.append(case_path.name)
    for lf in loaded_files:
        if lf not in mat_files:
            mat_files.append(lf)
    if not mat_files and case_path:
        mat_files.append(case_path.name)

    watchlist = _detect_watchlist(paras)
    for le in watchlist.get("lost_equations") or []:
        warnings.append(f"material_limit: {le}")

    mat_hashes: dict[str, str] = {}
    if case_path and case_path.is_file():
        try:
            mat_hashes[case_path.name] = sha256_file(case_path)[:16]
        except Exception:
            pass
    for lf in loaded_files:
        fp = inp / lf
        if fp.is_file():
            try:
                mat_hashes[lf] = sha256_file(fp)[:16]
            except Exception:
                pass

    index: dict[str, Any] = {
        "version": VERSION,
        "case_id": case_id,
        "paper_id": paper_id,
        "material_version": material_version,
        "case_path": str(case_path) if case_path else None,
        "case_obj": case_obj,
        "question_path": qpath,
        "questions": questions,
        "paragraphs": paras,
        "chunks": chunks,
        "warnings": warnings,
        "unreadable_files": unreadable_files,
        "material_files": mat_files,
        "material_hashes": mat_hashes,
        "manifest_ids": manifest,
        "missing_ids": missing_manifest,
        "output_contract": case_obj.get("output_contract") if isinstance(case_obj.get("output_contract"), dict) else {},
        "title": src.get("title") or case_obj.get("title") or file_meta.get("title"),
        "doi": src.get("doi") or case_obj.get("doi") or file_meta.get("doi"),
        "task_instruction": str(
            case_obj.get("task_instruction")
            or case_obj.get("task_instructions")
            or case_obj.get("instruction")
            or case_obj.get("instructions")
            or ""
        ).strip(),
        "watchlist": watchlist,
    }
    write_json_atomic(_wpath(work_str, "index.json"), index, indent=1)
    write_json_atomic(_wpath(work_str, "scan.json"), watchlist, indent=2)
    if not _wpath(work_str, "read_log.json").is_file():
        write_json_atomic(_wpath(work_str, "read_log.json"), {"read": [], "searches": []}, indent=1)

    # Export clean full-paper markdown to work dir for optional file reads
    md_lines = [f"# Full Paper Paragraphs — {paper_id} ({len(paras)} paragraphs)", ""]
    for u in paras:
        md_lines.append(f"### [{u['id']}] ({u.get('section') or '-'} | {u['role']})\n{u['text']}\n")
    write_text_atomic(_wpath(work_str, "full-paper-paragraphs.md"), "\n".join(md_lines))

    # Write non-overwriting honest early skeleton checkpoint immediately
    _finalize(work_str, out_str, skeleton=True, quiet=True, strict=False)

    # Print compact <=7.4 KB UTF-8 digest
    lines: list[str] = [
        f"litqa {VERSION} prep OK",
        f"case_id={case_id} | paper_id={paper_id} | material_version={material_version}",
    ]
    if index.get("title"):
        lines.append(f"title: {str(index['title'])[:160]}")
    lines.append(f"material: {len(paras)} paragraphs ({len(body)} body, {len(refs)} refs) from {index['material_files']}")
    if index.get("task_instruction"):
        ti_clean = re.sub(r"\s+", " ", str(index["task_instruction"])).strip()
        lines.append(f"CASE_INSTRUCTION: {ti_clean[:560]}")
    for w in warnings[:10]:
        lines.append(f"WARNING {w}")

    lines.append("\nQUESTIONS (answer every part; use exact question_id & part letters):")
    for q in questions:
        lines.append(f"- {q['question_id']}: {q['question']}")
        if len(q["parts"]) > 1:
            for pt in q["parts"]:
                lines.append(f"    ({pt['part']}) {pt['text']}")

    head_lines = list(lines)
    sec_lines: list[str] = ["\nSECTION MAP (id range | role | section):"]
    sec_rows: list[tuple[str, str, str, str]] = []
    last_key: tuple[str, str] | None = None
    start_id = prev_id = ""
    for u in paras:
        k = (u.get("section") or "-", u["role"])
        if k != last_key:
            if last_key is not None:
                sec_rows.append((start_id, prev_id, last_key[1], last_key[0]))
            last_key, start_id = k, u["id"]
        prev_id = u["id"]
    if last_key is not None:
        sec_rows.append((start_id, prev_id, last_key[1], last_key[0]))
    for a, b, role, sec in sec_rows[:35]:
        rng = f"{a}..{b}" if a != b else a
        sec_lines.append(f"  {rng} | {role} | {sec[:64]}")
    if len(sec_rows) > 35:
        sec_lines.append(f"  ... ({len(sec_rows) - 35} more sections)")

    tail_lines: list[str] = []
    tail_lines.append(f"\ntables: {', '.join(watchlist['tables'][:20]) or 'none'}")
    tail_lines.append(f"figure_captions: {', '.join(watchlist['figures'][:20]) or 'none'}")

    if watchlist["table_note_links"]:
        pairs = [f"{t}<->{','.join(ns)}" for t, ns in list(watchlist["table_note_links"].items())[:8]]
        tail_lines.append(f"WATCH TABLE_NOTE_LINKS: {' | '.join(pairs)}")
    if watchlist["errata_pids"]:
        tail_lines.append(f"WATCH ERRATA: {', '.join(watchlist['errata_pids'])}")
    if watchlist["limitation_pids"]:
        tail_lines.append(f"WATCH LIMITATIONS/UNMEASURED: {', '.join(watchlist['limitation_pids'])}")
    if watchlist["orphan_numbers"]:
        tail_lines.append("CHECK ORPHAN_NUMBERS (in abstract/conclusion, absent from body — verify conflict/rounding):")
        for item in watchlist["orphan_numbers"][:5]:
            tail_lines.append("  " + item)
    if watchlist["table_sanity"]:
        tail_lines.append("CHECK TABLE_SANITY (arithmetic inconsistency — verify & record as conflict if relevant):")
        for item in watchlist["table_sanity"][:5]:
            tail_lines.append("  " + item)
    if watchlist.get("neg_rationale_pids"):
        tail_lines.append(f"WATCH NEG_CONTROL/OMISSION_RATIONALE: {', '.join(watchlist['neg_rationale_pids'])}")
    if watchlist.get("stat_groups_scales"):
        tail_lines.append("WATCH STAT_GROUPS/UNIT_SCALES: " + " | ".join(watchlist["stat_groups_scales"][:3]))
    if watchlist.get("bounds_and_df"):
        tail_lines.append("CHECK BOUNDS_AND_DF: " + " | ".join(watchlist["bounds_and_df"][:3]))

    n_chunks = len(chunks)
    chunk_brief = ", ".join(
        f"{ci}=[{ch[0]}..{ch[-1]}]" if len(ch) > 1 else f"{ci}=[{ch[0]}]"
        for ci, ch in enumerate(chunks[:20], 1)
    )
    if n_chunks > 20:
        chunk_brief += f", ... (+{n_chunks - 20})"
    task_md_path = inp / "task.md"
    if task_md_path.is_file():
        try:
            t_raw = re.sub(r"\s+", " ", task_md_path.read_text(encoding="utf-8", errors="replace")).strip()
            if t_raw:
                tail_lines.append(f"\nTASK_MD: {t_raw[:480]}")
        except Exception:
            pass
    tail_lines.append(f"\nCHUNKS ({n_chunks}): {chunk_brief}")
    if n_chunks <= 4:
        tail_lines.append(f"PACE: compact paper ({n_chunks} chunks) -> read 1..{n_chunks} (1/call), 1 batched grep/python check, then write 1 question/turn (NEVER parallel ans_1+ans_2!) + final (target 12-16 req; accuracy > brevity; never punt conditions).")
    else:
        tail_lines.append(f"PACE: long paper ({n_chunks} chunks) -> read 1..{n_chunks} (1/call, NEVER chain `;`), 1-2 sweeps, then write 1 question/turn (NEVER parallel ans_1+ans_2 — 16k limit!) + final (target 16-24 req; accuracy > brevity).")
    tail_lines.append(f"SKELETON: {out / 'result.json'} written (status=partial until `final`).")
    tail_lines.append(_clock_line(work_str, index))

    def _fits(txt: str) -> bool:
        return len(txt) <= STDOUT_SAFE_CAP and len(txt.encode("utf-8")) <= STDOUT_SAFE_BYTES

    digest_text = "\n".join(head_lines + sec_lines + tail_lines)
    if not _fits(digest_text):
        # Middle-trim SECTION MAP first so radars, CHUNKS, PACE & CLOCK are NEVER lost
        trimmed_sec = list(sec_lines)
        while len(trimmed_sec) > 2:
            trimmed_sec.pop()
            cand = "\n".join(head_lines + trimmed_sec + ["  ... (section map trimmed; radars/chunks preserved)"] + tail_lines)
            if _fits(cand):
                digest_text = cand
                break
        else:
            # Drop section map entirely while keeping head + full radars/chunks/pace tail
            cand = "\n".join(head_lines + ["\nSECTION MAP: (omitted for 8KB safety; see CHUNKS below)"] + tail_lines)
            if _fits(cand):
                digest_text = cand
            else:
                # Extreme case: preserve tail (radars/chunks/pace/clock) and trim only sub-part echo lines from head
                compact_head = [ln for ln in head_lines if not ln.startswith("    (")]
                cand2 = "\n".join(compact_head + tail_lines)
                if _fits(cand2):
                    digest_text = cand2
                else:
                    tail_str = "\n".join(tail_lines)
                    budget_b = max(400, STDOUT_SAFE_BYTES - len(tail_str.encode("utf-8")) - 80)
                    head_str = "\n".join(compact_head)
                    while len(head_str.encode("utf-8")) > budget_b and len(head_str) > 200:
                        head_str = head_str[:-120]
                    digest_text = head_str + "\n...(head trimmed; radars/chunks preserved)\n" + tail_str
    print(digest_text)
    return 0


# ------------------------------------------------------------------ cmd: read
def cmd_read(args: list[str]) -> int:
    work_str = _default_work()
    force = False
    pos: list[str] = []
    i = 0
    while i < len(args):
        if args[i] == "--work" and i + 1 < len(args):
            work_str = args[i + 1]; i += 2
        elif args[i] == "--force":
            force = True; i += 1
        else:
            pos.append(args[i]); i += 1

    idx = _need_index(work_str)
    st = _count_work_state(work_str, idx)
    el = _elapsed_s(work_str)
    if not force and el >= PACE_GATE_SECONDS and st["drafts"] == 0:
        msg = (
            f"!!! PACE BLOCK (t={el}s >= {PACE_GATE_SECONDS}s with 0 drafts): "
            "STOP reading chunks and write /app/work/litqa/ans_1.json + run `litqa.py final` NOW! "
            "(Pass --force only if an asked section is genuinely unread.)"
        )
        print(msg)
        print(_clock_line(work_str, idx))
        return 0
    chunks = idx["chunks"]
    if not chunks:
        print("No body chunks available (check prep warnings).")
        print(_clock_line(work_str, idx))
        return 0
    a = int(pos[0]) if pos and pos[0].isdigit() else 1
    b = int(pos[1]) if len(pos) > 1 and pos[1].isdigit() else a
    by = {u["id"]: u for u in idx["paragraphs"]}
    out_parts: list[str] = []
    read_ids: list[str] = []
    total_len = 0
    total_bytes = 0

    for c in range(a, b + 1):
        if c < 1 or c > len(chunks):
            continue
        sec: str | None = None
        part = [f"=== chunk {c}/{len(chunks)} ==="]
        c_ids: list[str] = []
        for pid in chunks[c - 1]:
            u = by[pid]
            if u.get("section") != sec:
                sec = u.get("section")
                part.append(f"## {sec or '-'} [{u['role']}]")
            part.append(_fmt_unit(u).rstrip())
            c_ids.append(pid)
        block = "\n".join(part)
        b_bytes = len(block.encode("utf-8"))
        if out_parts and (total_len + len(block) > STDOUT_SAFE_CAP or total_bytes + b_bytes > STDOUT_SAFE_BYTES):
            out_parts.append(f"(stopped before chunk {c} to stay under 8KB tool limit; read chunk {c} next)")
            break
        out_parts.append(block)
        total_len += len(block)
        total_bytes += b_bytes
        read_ids.extend(c_ids)

    _log_activity(work_str, ids=read_ids)
    log = read_json_strict(_wpath(work_str, "read_log.json"))
    n_body = sum(1 for u in idx["paragraphs"] if u["role"] != "references")
    r_body = sum(1 for u in idx["paragraphs"] if u["role"] != "references" and u["id"] in set(log["read"]))
    print("\n".join(out_parts))
    print(f"[read {len(read_ids)} paras | body coverage {r_body}/{n_body}] {_clock_line(work_str)}")
    return 0


# ------------------------------------------------------------------ cmd: show
def cmd_show(args: list[str]) -> int:
    work_str = _default_work()
    show_sents = False
    pos: list[str] = []
    i = 0
    while i < len(args):
        if args[i] == "--work" and i + 1 < len(args):
            work_str = args[i + 1]; i += 2
        elif args[i] == "--sents":
            show_sents = True; i += 1
        else:
            pos.append(args[i]); i += 1

    idx = _need_index(work_str)
    by = {u["id"]: u for u in idx["paragraphs"]}
    shown_ids: list[str] = []
    total = 0
    for token in pos:
        seg = 1
        pid = token
        if "@" in token:
            pid, sg = token.rsplit("@", 1)
            seg = int(sg) if sg.isdigit() and int(sg) >= 1 else 1
        u = by.get(pid)
        if not u:
            cands = [k for k in by if k.lower().endswith(pid.lower())]
            u = by.get(cands[0]) if len(cands) == 1 else None
        if not u:
            print(f"[{pid}] NOT FOUND")
            continue
        rendered = f"## {u.get('section') or '-'} [{u['role']}]\n{_fmt_unit(u, seg=seg, show_sents=show_sents)}"
        if total and total + len(rendered) > STDOUT_SAFE_CAP:
            print(f"(output limit reached before {u['id']}; call `show {u['id']}` separately)")
            break
        print(rendered.rstrip())
        total += len(rendered)
        shown_ids.append(u["id"])
    _log_activity(work_str, ids=shown_ids)
    print(_clock_line(work_str))
    return 0


# ------------------------------------------------------------------ cmd: grep
def cmd_grep(args: list[str]) -> int:
    work_str = _default_work()
    max_hits = 25
    force_icase = False
    fixed_strings = False
    pat_parts: list[str] = []
    i = 0
    stop_opts = False
    while i < len(args):
        tok = args[i]
        if not stop_opts and tok == "--":
            stop_opts = True; i += 1
        elif not stop_opts and tok == "--work" and i + 1 < len(args):
            work_str = args[i + 1]; i += 2
        elif not stop_opts and tok == "--max" and i + 1 < len(args):
            max_hits = int(args[i + 1]); i += 2
        elif not stop_opts and tok in ("-i", "--ignore-case"):
            force_icase = True; i += 1
        elif not stop_opts and tok in ("-F", "--fixed-strings"):
            fixed_strings = True; i += 1
        elif not stop_opts and tok in ("-E", "--extended-regexp", "-n", "--line-number"):
            i += 1
        elif not stop_opts and tok in ("-e", "--regexp") and i + 1 < len(args):
            pat_parts.append(args[i + 1]); i += 2
        else:
            pat_parts.append(tok); i += 1

    idx = _need_index(work_str)
    pat = " ".join(pat_parts).strip()
    if not pat:
        sys.exit("Usage: litqa.py grep [-i] 'REGEX' [--max 25]")
    try:
        eff_pat = re.escape(pat) if fixed_strings else pat
        rx = re.compile(eff_pat, re.IGNORECASE) if force_icase else _smart_regex(eff_pat)
    except re.error as exc:
        sys.exit(f"bad regex: {exc}")

    hits: list[tuple[str, str, str]] = []
    for u in idx["paragraphs"]:
        m = rx.search(u["text"])
        if m:
            s = max(0, m.start() - 105)
            e = min(len(u["text"]), m.end() + 105)
            hits.append((u["id"], u["role"], u["text"][s:e].replace("\n", " ")))

    print(f"grep /{pat}/: {len(hits)} matching paragraphs")
    tot = 0
    for pid, role, snip in hits[:max_hits]:
        ln = f"[{pid} {role}] ...{snip}..."
        tot += len(ln)
        if tot > STDOUT_SAFE_CAP - 300:
            print("(truncated for 8KB safety; narrow regex or use `show ID`)")
            break
        print(ln)
    _log_activity(work_str, search={"pattern": pat, "hits": len(hits), "ids": [h[0] for h in hits[:50]]})
    print(_clock_line(work_str, idx))
    return 0


# ------------------------------------------------------------------ cmd: scan
def cmd_scan(args: list[str]) -> int:
    work_str = _default_work()
    mod: str | None = None
    i = 0
    while i < len(args):
        if args[i] == "--work" and i + 1 < len(args):
            work_str = args[i + 1]; i += 2
        else:
            mod = args[i]; i += 1
    idx = _need_index(work_str)
    sp = _wpath(work_str, "scan.json")
    scan = read_json_strict(sp) if sp.is_file() else (idx.get("watchlist") or {})
    if mod:
        key = next((k for k in scan if k.lower() == mod.lower() or mod.lower() in k.lower()), None)
        if not key:
            print(f"Unknown scan module {mod!r}; available: {', '.join(sorted(scan.keys()))}")
            return 1
        out = json.dumps({key: scan[key]}, ensure_ascii=False, indent=2)
    else:
        out = json.dumps(scan, ensure_ascii=False, indent=2)
    if len(out.encode("utf-8")) > STDOUT_SAFE_BYTES - 200:
        out = out[: STDOUT_SAFE_CAP - 240] + "\n...(truncated; specify module name)"
    print(out)
    print(_clock_line(work_str, idx))
    return 0


# ------------------------------------------------------------------ cmd: template
def cmd_template(args: list[str]) -> int:
    work_str = _default_work()
    i = 0
    while i < len(args):
        if args[i] == "--work" and i + 1 < len(args):
            work_str = args[i + 1]; i += 2
        else:
            i += 1
    idx = _need_index(work_str)
    skels = []
    for q in idx["questions"]:
        skels.append({
            "question_id": q["question_id"],
            "status": "answered",
            "answer": "<concise complete answer in question language>",
            "conditions": ["<scope/sample/temp/time/n>"],
            "claims": [
                {
                    "part": p["part"],
                    "text": f"<claim for ({p['part']}): {p['text'][:60]}>",
                    "basis": "measured",
                    "evidence": [{"paragraph_id": "<PID>", "quote": "<exact verbatim substring>"}],
                }
                for p in q["parts"]
            ],
            "not_reported": [],
            "unanswered_parts": [],
            "conflicts": [],
        })
    print(json.dumps(skels, ensure_ascii=False, indent=2)[: STDOUT_SAFE_CAP - 150])
    return 0


# ------------------------------------------------------------------ ref expansion
def _expand_refs(
    refs: list[Any],
    groups: dict[str, list[Any]],
    by: dict[str, dict[str, Any]],
) -> tuple[list[dict[str, str]], list[str]]:
    """Expand compact refs ('P12:2', 'P12:2-4', 'P12', '@cond') or dict items to verbatim quotes."""
    expanded: list[dict[str, str]] = []
    errs: list[str] = []

    def _flatten(items: list[Any], depth: int = 0) -> list[Any]:
        if depth > 4:
            return []
        out: list[Any] = []
        for it in items:
            if isinstance(it, dict):
                out.append(it)
                continue
            s = str(it or "").strip()
            if not s:
                continue
            if s.startswith("@"):
                gname = s[1:]
                if gname in groups:
                    out.extend(_flatten(groups[gname], depth + 1))
                else:
                    errs.append(f"unknown source_group {s!r}")
            else:
                out.append(s)
        return out

    seen_ev: set[tuple[str, str]] = set()
    for token in _flatten(refs):
        if isinstance(token, dict):
            pid = str(token.get("paragraph_id") or token.get("pid") or "").strip()
            quote = str(token.get("quote") or "").strip()
            if not pid:
                errs.append(f"group evidence dict missing paragraph_id: {token!r}")
                continue
            key = (pid, quote)
            if key not in seen_ev:
                seen_ev.add(key)
                expanded.append({"paragraph_id": pid, "quote": quote})
            continue
        if ":" in token:
            pid, span_spec = token.rsplit(":", 1)
            pid = pid.strip()
            u = by.get(pid)
            if not u:
                cands = [k for k in by if k.endswith(pid) and pid]
                u = by.get(cands[0]) if len(cands) == 1 else None
            if not u:
                errs.append(f"ref {token!r}: paragraph {pid!r} not found")
                continue
            spans = u.get("spans") or _split_spans(u["text"])
            m_rng = re.fullmatch(r"(\d+)(?:-(\d+))?", span_spec.strip())
            if not m_rng:
                errs.append(f"ref {token!r}: invalid span specifier {span_spec!r}")
                continue
            s1 = int(m_rng.group(1))
            s2 = int(m_rng.group(2)) if m_rng.group(2) else s1
            if s1 < 1 or s2 < s1 or s2 > len(spans):
                errs.append(f"ref {token!r}: span {s1}-{s2} out of range 1..{len(spans)}")
                continue
            # Preserve exact slice from original paragraph text when contiguous
            selected = spans[s1 - 1 : s2]
            first_idx = u["text"].find(selected[0])
            last_idx = u["text"].find(selected[-1], max(0, first_idx))
            if first_idx != -1 and last_idx != -1:
                quote = u["text"][first_idx : last_idx + len(selected[-1])]
            else:
                quote = " ".join(selected)
            key = (u["id"], quote)
            if key not in seen_ev:
                seen_ev.add(key)
                expanded.append({"paragraph_id": u["id"], "quote": quote})
        else:
            u = by.get(token)
            if not u:
                cands = [k for k in by if k.endswith(token) and token]
                u = by.get(cands[0]) if len(cands) == 1 else None
            if not u:
                errs.append(f"ref {token!r}: paragraph not found")
                continue
            quote = u["text"][:320] if len(u["text"]) > 360 else u["text"]
            key = (u["id"], quote)
            if key not in seen_ev:
                seen_ev.add(key)
                expanded.append({"paragraph_id": u["id"], "quote": quote})
    return expanded, errs


def _load_drafts(work: str) -> tuple[list[dict[str, Any]], dict[str, list[Any]], list[str]]:
    wdir = _wpath(work)
    groups: dict[str, list[Any]] = {}
    items: list[dict[str, Any]] = []
    errs: list[str] = []
    gp = wdir / "source_groups.json"
    if gp.is_file():
        try:
            raw_g = read_json_strict(gp)
            if isinstance(raw_g, dict):
                for k, v in raw_g.items():
                    if isinstance(v, list):
                        groups[str(k)] = [x if isinstance(x, dict) else str(x) for x in v]
            else:
                errs.append("source_groups.json: root must be a JSON object")
        except Exception as exc:
            errs.append(f"source_groups.json: invalid JSON ({exc})")

    cand_files: list[pathlib.Path] = []
    seen_p: set[str] = set()
    for pat in ("ans_*.json", "Q*.json", "q*.json", "answers.json", "draft.json"):
        for fp in sorted(wdir.glob(pat)):
            if str(fp) not in seen_p and fp.name not in ("index.json", "read_log.json", "t0.json", "source_groups.json"):
                seen_p.add(str(fp))
                cand_files.append(fp)

    for fp in cand_files:
        try:
            obj = read_json_strict(fp)
        except Exception as exc:
            errs.append(f"{fp.name}: invalid JSON ({exc})")
            continue
        if isinstance(obj, dict) and isinstance(obj.get("source_groups"), dict):
            for k, v in obj["source_groups"].items():
                if isinstance(v, list):
                    groups[str(k)] = [x if isinstance(x, dict) else str(x) for x in v]
        if isinstance(obj, dict) and isinstance(obj.get("answers"), list):
            items.extend(x for x in obj["answers"] if isinstance(x, dict))
        elif isinstance(obj, dict) and obj.get("question_id"):
            items.append(obj)
        elif isinstance(obj, list):
            items.extend(x for x in obj if isinstance(x, dict))
        else:
            errs.append(f"{fp.name}: missing question_id or answers[]")

    # Apply non-destructive patch_*.json / overrides.json files in sorted order
    patch_files: list[pathlib.Path] = []
    for pat in ("patch_*.json", "overrides*.json"):
        for fp in sorted(wdir.glob(pat)):
            if fp.is_file() and fp not in patch_files:
                patch_files.append(fp)
    if patch_files and items:
        by_qid = {str(d.get("question_id") or "").strip(): d for d in items if isinstance(d, dict)}
        for pf in patch_files:
            try:
                pobj = read_json_strict(pf)
            except Exception as exc:
                errs.append(f"{pf.name}: invalid JSON ({exc})")
                continue
            plist = pobj if isinstance(pobj, list) else (pobj.get("patches") if isinstance(pobj, dict) and isinstance(pobj.get("patches"), list) else ([pobj] if isinstance(pobj, dict) else []))
            for patch in plist:
                if not isinstance(patch, dict):
                    continue
                pqid = str(patch.get("question_id") or "").strip()
                tgt = by_qid.get(pqid)
                if not tgt:
                    # Try suffix match (Q1 <-> C01-Q1)
                    cands = [k for k in by_qid if pqid and (k.endswith(pqid) or pqid.endswith(k))]
                    tgt = by_qid[cands[0]] if len(cands) == 1 else None
                if not tgt:
                    errs.append(f"{pf.name}: patch target question_id {pqid!r} not found")
                    continue
                _ALLOWED_PATCH_KEYS = {
                    "question_id", "status", "answer", "conditions", "claims",
                    "unanswered_parts", "not_reported", "conflicts",
                    "add_conditions", "add_unanswered_parts", "add_not_reported",
                    "add_conflicts", "delete_claims", "replace_claims", "add_claims",
                }
                unk_keys = sorted(k for k in patch if k not in _ALLOWED_PATCH_KEYS)
                if unk_keys:
                    errs.append(f"{pf.name}: unsupported patch key(s) {unk_keys} (use claims/replace_claims/add_claims/delete_claims/status/answer/conditions/not_reported/unanswered_parts/conflicts)")
                for sk in ("status", "answer", "conditions", "claims", "unanswered_parts", "not_reported", "conflicts"):
                    if sk in patch:
                        tgt[sk] = patch[sk]
                if isinstance(patch.get("add_conditions"), list):
                    tgt.setdefault("conditions", []).extend(str(x) for x in patch["add_conditions"] if str(x).strip())
                if isinstance(patch.get("add_unanswered_parts"), list):
                    tgt.setdefault("unanswered_parts", []).extend(patch["add_unanswered_parts"])
                if isinstance(patch.get("add_not_reported"), list):
                    tgt.setdefault("not_reported", []).extend(patch["add_not_reported"])
                if isinstance(patch.get("add_conflicts"), list):
                    tgt.setdefault("conflicts", []).extend(patch["add_conflicts"])
                if isinstance(patch.get("delete_claims"), list):
                    del_set = {str(x) for x in patch["delete_claims"]}
                    kept = []
                    for ci, cl in enumerate(tgt.get("claims") or [], 1):
                        cid = str(cl.get("claim_id") or f"{pqid}-C{ci}") if isinstance(cl, dict) else ""
                        if cid not in del_set and str(ci) not in del_set:
                            kept.append(cl)
                    tgt["claims"] = kept
                if isinstance(patch.get("replace_claims"), dict):
                    rep_map = patch["replace_claims"]
                    matched_rep: set[str] = set()
                    new_cl = []
                    for ci, cl in enumerate(tgt.get("claims") or [], 1):
                        cid = str(cl.get("claim_id") or f"{pqid}-C{ci}") if isinstance(cl, dict) else ""
                        if cid in rep_map and isinstance(rep_map[cid], dict):
                            merged = dict(cl)
                            merged.update(rep_map[cid])
                            new_cl.append(merged)
                            matched_rep.add(cid)
                        elif str(ci) in rep_map and isinstance(rep_map[str(ci)], dict):
                            merged = dict(cl)
                            merged.update(rep_map[str(ci)])
                            new_cl.append(merged)
                            matched_rep.add(str(ci))
                        else:
                            new_cl.append(cl)
                    tgt["claims"] = new_cl
                    unmatched_rep = sorted(k for k in rep_map if k not in matched_rep)
                    if unmatched_rep:
                        errs.append(f"{pf.name}: replace_claims id(s) {unmatched_rep} not found in {pqid}")
                if isinstance(patch.get("add_claims"), list):
                    tgt.setdefault("claims", []).extend(x for x in patch["add_claims"] if isinstance(x, dict))
    return items, groups, errs


def _extract_verbatim_span_for_number(num_tok: str, claim_text: str, para_text: str) -> str | None:
    """Deterministically extract a verbatim <=240-char sentence/table-row from para_text containing num_tok."""
    if not para_text or not num_tok:
        return None
    # Split into table lines first if pipe table, else sentences
    if "|" in para_text and "\n" in para_text:
        candidates = [ln.strip() for ln in para_text.splitlines() if ln.strip()]
    else:
        candidates = _split_spans(para_text)
    if not candidates:
        candidates = [para_text]

    hits: list[str] = []
    for seg in candidates:
        if claim_number_matches_bank(num_tok, claim_text, source_number_bank(seg)):
            hits.append(seg)
    if not hits:
        return None
    best = min(hits, key=len)
    if len(best) <= 260 and ground_quote_fast_verbatim(best, para_text)["matched"]:
        return best

    # Slice a clean word-boundary verbatim window <=240 chars around the target number inside best
    cands = {num_tok, num_tok.lstrip("-")}
    pos = -1
    for c in cands:
        idx = best.find(c)
        if idx != -1:
            pos = idx
            break
    if pos == -1:
        # Match normalized canonical token via regex scan
        for m in re.finditer(r"[-−+]?\d+(?:,\d{3})*(?:\.\d+)?", best):
            if claim_number_matches_bank(num_tok, claim_text, source_number_bank(m.group(0))):
                pos = m.start()
                break
    if pos == -1:
        pos = 0
    lo = max(0, pos - 90)
    hi = min(len(best), pos + 130)
    while lo > 0 and not best[lo - 1].isspace():
        lo -= 1
    while hi < len(best) and not best[hi].isspace():
        hi += 1
    window = best[lo:hi].strip(" ,;")
    if window and ground_quote_fast_verbatim(window, para_text)["matched"]:
        return window
    return None


def _ground_across_corpus(
    pid: str,
    quote: str,
    by: dict[str, dict[str, Any]],
    paper_id: str,
) -> tuple[dict[str, Any], str | None]:
    """Ground quote in cited paragraph, auto-repair wrong paragraph_id, or fuzzy-snap."""
    orig_pid = pid
    if pid not in by and pid:
        cands = [k for k in by if k.endswith(pid)]
        if len(cands) == 1:
            pid = cands[0]

    rec: dict[str, Any] = {"paper_id": paper_id, "paragraph_id": pid, "quote": quote}

    # Step 1: fast O(len) exact / normalized match in cited paragraph (zero fuzzy loops)
    if pid in by:
        res = ground_quote_fast_verbatim(quote, by[pid]["text"])
        if res["matched"]:
            rec.update(quote=res["quote"], verified="verbatim", match_level=res["level"], section=by[pid].get("section"))
            return rec, None

    # Step 2: fast O(len) scan across corpus for wrong paragraph_id (NEVER run L5 fuzzy across corpus!)
    for other_pid, u in by.items():
        if other_pid == pid:
            continue
        res_other = ground_quote_fast_verbatim(quote, u["text"])
        if res_other["matched"]:
            rec.update(
                paragraph_id=other_pid,
                quote=res_other["quote"],
                verified="verbatim_id_repaired",
                match_level=res_other["level"],
                section=u.get("section"),
            )
            return rec, f"quote found in {other_pid} (not {orig_pid or '(none)'}); paragraph_id repaired"

    # Step 3: JATS / ordered elided '...' / >=0.86 fuzzy snap ONLY ONCE on cited paragraph
    if pid in by:
        res_f = ground_quote_in_paragraph(quote, by[pid]["text"])
        if res_f["matched"]:
            ver = res_f["verified"]
            rec.update(
                quote=res_f["quote"],
                verified=ver,
                match_level=res_f["level"],
                section=by[pid].get("section"),
            )
            if res_f.get("segments"):
                rec["_segments"] = res_f["segments"]
            note = None if ver == "verbatim" else f"quote snapped ({res_f['level']}) to exact source text in {pid}"
            return rec, note

    if pid in by:
        rec["section"] = by[pid].get("section")
    rec.update(verified="NOT_FOUND", match_level=None)
    return rec, None


# ------------------------------------------------------------------ companion emitters
def _flat_md_quote(q: str) -> str:
    return re.sub(r"\s*\r?\n\s*", " / ", str(q or "").strip())


def _write_answers_md(out_dir: pathlib.Path, result: dict[str, Any], idx: dict[str, Any], check: dict[str, Any]) -> None:
    paper_id = result.get("paper_id") or idx.get("paper_id") or "unknown"
    case_id = result.get("case_id") if "case_id" in result else idx.get("case_id")
    mat_ver = result.get("material_version") or idx.get("material_version") or ""
    overall_st = result.get("status") or "partial"
    lines = [
        f"# Literature QA Report — {idx.get('title') or paper_id}",
        "",
        f"- **case_id**: `{case_id}` | **paper_id**: `{paper_id}` | "
        f"**material_version**: `{mat_ver}` | **status**: **{overall_st}** | **skill**: `literature-qa {VERSION}`",
        "",
    ]
    for a in result.get("answers") or []:
        lines += [f"## {a.get('question_id')} [{a.get('status')}]", "", f"**Q:** {a.get('question', '')}", "", f"**A:** {a.get('answer', '')}", ""]
        if a.get("status_note"):
            lines += [f"> *Status reconciliation*: {a['status_note']}", ""]
        if a.get("conditions"):
            lines += ["**Conditions:**"] + [f"- {str(x)}" for x in a["conditions"]] + [""]
        for c in a.get("claims") or []:
            pt = f", part {c['part']}" if c.get("part") else ""
            lines.append(f"- **`{c.get('claim_id')}`** ({c.get('kind')}/{c.get('basis')}{pt}): {c.get('text', '')}")
            evs = c.get("evidence") or []
            if evs:
                for e in evs:
                    ml = f"/{e['match_level']}" if e.get("match_level") else ""
                    lines.append(f"  - `{e.get('paragraph_id')}` ({e.get('verified')}{ml}): \"{_flat_md_quote(e.get('quote', ''))}\"")
            else:
                lines.append("  - *(no evidence)*")
        for n in a.get("not_reported") or []:
            lines.append(f"- **Not reported** (part {n.get('part') or '-'}): {n.get('item')} | searched `{n.get('searched')}` -> hits `{n.get('search_hits')}`")
        for u in a.get("unanswered_parts") or []:
            if isinstance(u, dict):
                lines.append(f"- **Unanswered** (part {u.get('part') or '-'}): {u.get('text')} — {u.get('reason')}")
            else:
                lines.append(f"- **Unanswered**: {u}")
        for cf in a.get("conflicts") or []:
            sa = cf.get("a") if isinstance(cf.get("a"), dict) else {}
            sb = cf.get("b") if isinstance(cf.get("b"), dict) else {}
            lines.append(f"- **Conflict**: {cf.get('what')}")
            lines.append(f"  - Side A `{sa.get('paragraph_id')}` ({sa.get('verified')}): \"{_flat_md_quote(sa.get('quote', ''))}\"")
            lines.append(f"  - Side B `{sb.get('paragraph_id')}` ({sb.get('verified')}): \"{_flat_md_quote(sb.get('quote', ''))}\"")
            lines.append(f"  - **Resolution**: {cf.get('resolution')}")
        lines.append("")

    cv = result.get("coverage") if isinstance(result.get("coverage"), dict) else {}
    lines += ["## Coverage & Provenance", "", f"- **Body read**: {cv.get('paragraphs_read', 'unknown')}"]
    read_secs = cv.get("read_sections") or []
    if read_secs:
        lines.append("- **Read sections**: " + "; ".join(f"`{s['section']}` ({s['paragraphs']}, {s['read']}/{s['total']})" for s in read_secs))
    part_secs = cv.get("partially_read_sections") or []
    if part_secs:
        lines.append("- **Partially read sections**: " + "; ".join(f"`{s['section']}` ({s['paragraphs']}, {s['read']}/{s['total']})" for s in part_secs))
    for sec in cv.get("unread_sections") or []:
        lines.append(f"- **Unread** `{sec['section']}` ({sec['paragraphs']}): {sec.get('reason')}")
    kw_s = cv.get("keyword_searches") or []
    if kw_s:
        lines.append("- **Keyword searches**: " + "; ".join(f"`/{s.get('pattern')}/` ({s.get('hits')} hits)" for s in kw_s[-15:]))
    mat_w = cv.get("material_warnings") or []
    if mat_w:
        lines.append("- **Material warnings**: " + "; ".join(str(w) for w in mat_w))
    prov = result.get("provenance") if isinstance(result.get("provenance"), dict) else {}
    mhashes = prov.get("material_hashes") or {}
    if mhashes:
        lines.append("- **Material SHA-256 (16-hex)**: " + ", ".join(f"`{k}`=`{v}`" for k, v in mhashes.items()))

    ver = result.get("verification") if isinstance(result.get("verification"), dict) else {}
    lines += [
        "",
        "## Verification Summary",
        "",
        "| Metric | Value |",
        "|---|---:|",
    ]
    for vk, vv in ver.items():
        lines.append(f"| `{vk}` | `{vv}` |")
    lines.append("")
    if check.get("repairs"):
        lines.append("### Automated Repairs")
        for rp in check["repairs"][:20]:
            lines.append(f"- {rp}")
        lines.append("")
    if check.get("advisories"):
        lines.append("### Advisories")
        for adv in check["advisories"][:15]:
            lines.append(f"- {adv}")
        lines.append("")
    if check.get("problems"):
        lines.append("### Open Problems")
        for p in check["problems"]:
            lines.append(f"- {p}")
        lines.append("")
    write_text_atomic(out_dir / "answers.md", "\n".join(lines))


def _write_evidence_csv(out_dir: pathlib.Path, rows: list[dict[str, Any]]) -> None:
    fields = ["question_id", "status", "claim_id", "part", "kind", "basis", "claim_text", "paper_id", "paragraph_id", "quote", "verified", "match_level"]
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=fields, extrasaction="ignore", lineterminator="\n")
    w.writeheader()
    for r in rows:
        w.writerow({k: ("" if r.get(k) is None else str(r.get(k)).replace("\n", " ")) for k in fields})
    write_text_atomic(out_dir / "evidence-links.csv", buf.getvalue())


# ------------------------------------------------------------------ deterministic polarity & inline-math guards
_UNIT_OPT = r"(%|LMH/bar|mg/L|μg/L|µg/L|ng/L|mM|μM|µM|nM|MPa|GPa|kPa|Pa|°C|K|eV|nm|μm|µm|mm|cm|ms|kg|mg|μg|µg|ng)?"
_ZH_POLARITY_RE = re.compile(
    r"(?:从|由)\s*([-−+]?\d+(?:\.\d+)?)\s*" + _UNIT_OPT +
    r"\s*(增加|上升|升高|增长|下降|降低|减少|跌落)(?:至|到)\s*([-−+]?\d+(?:\.\d+)?)\s*" + _UNIT_OPT
)
_EN_POLARITY_RE = re.compile(
    r"\b(increased|rose|grew|decreased|dropped|declined|fell|reduced)\s+from\s+"
    r"([-−+]?\d+(?:\.\d+)?)\s*" + _UNIT_OPT + r"\s+to\s+([-−+]?\d+(?:\.\d+)?)\s*" + _UNIT_OPT + r"\b",
    re.I,
)
_UP_VERBS = {"增加", "上升", "升高", "增长", "increased", "rose", "grew"}
_DOWN_VERBS = {"下降", "降低", "减少", "跌落", "decreased", "dropped", "declined", "fell", "reduced"}
_INLINE_EXPR_RE = re.compile(
    r"(?<![A-Za-z0-9_.^±+\-−*/×÷,(%])"
    r"(\(?\s*[-−+]?\d+(?:\.\d+)?%?(?:\s*[-−+*/×÷]\s*\(?\s*[-−+]?\d+(?:\.\d+)?%?\s*\)?){1,6}\s*\)?)"
    r"\s*(?<![!<>≠≈~])=\s*(?![=<>])([-−+]?\d+(?:\.\d+)?)(%)?(?![A-Za-z0-9_.\^×x/÷*+]|\s*[×x/÷*+\-−=])"
)
_QUOTED_ERR_CTX_RE = re.compile(r"(?:(?:原文|作者)(?:写|称|声称|报告)|误(?:写|算|标)|声称|stated|reported|claims?\s+that|instead\s+of|而非|实际应为)\s*$", re.I)


def _check_polarity_inversions(text: str) -> list[str]:
    errs: list[str] = []
    clean = str(text or "").replace("\u2212", "-")
    for m in _ZH_POLARITY_RE.finditer(clean):
        v1, u1, verb, v2, u2 = float(m.group(1)), (m.group(2) or ""), m.group(3), float(m.group(4)), (m.group(5) or "")
        if u1 and u2 and u1.lower() != u2.lower():
            continue
        if verb in _UP_VERBS and v2 < v1 - 1e-9:
            errs.append(f"upward verb '{verb}' contradicts {m.group(1)} -> {m.group(4)}")
        elif verb in _DOWN_VERBS and v2 > v1 + 1e-9:
            errs.append(f"downward verb '{verb}' contradicts {m.group(1)} -> {m.group(4)}")
    for m in _EN_POLARITY_RE.finditer(clean):
        verb, v1, u1, v2, u2 = m.group(1).lower(), float(m.group(2)), (m.group(3) or ""), float(m.group(4)), (m.group(5) or "")
        if u1 and u2 and u1.lower() != u2.lower():
            continue
        if verb in _UP_VERBS and v2 < v1 - 1e-9:
            errs.append(f"upward verb '{m.group(1)}' contradicts {m.group(2)} -> {m.group(4)}")
        elif verb in _DOWN_VERBS and v2 > v1 + 1e-9:
            errs.append(f"downward verb '{m.group(1)}' contradicts {m.group(2)} -> {m.group(4)}")
    return errs


def _check_inline_math(text: str) -> list[str]:
    errs: list[str] = []
    clean = str(text or "")
    for m in _INLINE_EXPR_RE.finditer(clean):
        ctx_before = clean[max(0, m.start() - 28) : m.start()]
        if _QUOTED_ERR_CTX_RE.search(ctx_before):
            continue
        raw_lhs, raw_rhs, rhs_pct = m.group(1).strip(), m.group(2).replace("\u2212", "-"), bool(m.group(3))
        if raw_lhs.count("(") != raw_lhs.count(")"):
            continue
        if re.fullmatch(r"(?:19|20)\d{2}\s*[-−]\s*(?:19|20)\d{2}", raw_lhs):
            continue
        if re.fullmatch(r"\d+\s*/\s*\d+", raw_lhs) and not rhs_pct and "." not in raw_rhs:
            continue
        norm_lhs = raw_lhs.replace("×", "*").replace("÷", "/").replace("\u2212", "-")
        try:
            rhs = float(raw_rhs)
        except Exception:
            continue
        # Evaluate both literal-percent-stripped (for e.g. 98.5% - 98.1% = 0.4, (a-b)/b*100% = 55%)
        # and fraction-percent semantics (for e.g. 120 * 15% = 18, 50% * 20% = 10%, 1 - 20% = 80%).
        candidates: list[float] = []
        has_pct = "%" in norm_lhs
        if has_pct:
            expr_frac = re.sub(r"(\d+(?:\.\d+)?)%", r"(\1/100)", norm_lhs)
            try:
                v_frac = safe_eval_expr(expr_frac)
                if rhs_pct:
                    candidates.append(v_frac * 100.0)
                else:
                    candidates.append(v_frac)
            except Exception:
                pass
            # Allow stripped % only for additive/pp differences or trailing * 100%
            if not re.search(r"%\s*[*/]|[*/]\s*\d+(?:\.\d+)?%(?!\s*$)", norm_lhs) or re.search(r"\*\s*100%\s*$", norm_lhs):
                try:
                    candidates.append(safe_eval_expr(norm_lhs.replace("%", "")))
                except Exception:
                    pass
        else:
            try:
                v_plain = safe_eval_expr(norm_lhs)
                candidates.append(v_plain)
                if rhs_pct and "* 100" not in norm_lhs and "*100" not in norm_lhs:
                    candidates.append(v_plain * 100.0)
            except Exception:
                pass
        if not candidates:
            continue
        if not any(abs(v - rhs) <= max(0.025 * abs(v), 0.06) for v in candidates):
            errs.append(f"inline expr '{raw_lhs}' evaluates to {candidates[0]:.4g}, not {raw_rhs}{'%' if rhs_pct else ''}")
    return errs


# ------------------------------------------------------------------ core finalize
def _finalize(
    work_str: str,
    out_str: str,
    *,
    skeleton: bool,
    quiet: bool,
    strict: bool,
    auto_quote: bool = False,
    force_write: bool = False,
) -> int:
    idx = _need_index(work_str)
    by = {u["id"]: u for u in idx["paragraphs"]}
    paper_id = str(idx["paper_id"])
    watchlist = idx.get("watchlist") or {}
    tn_links: dict[str, list[str]] = watchlist.get("table_note_links") or {}
    errata_set = set(watchlist.get("errata_pids") or [])
    limitation_set = set(watchlist.get("limitation_pids") or [])

    log_path = _wpath(work_str, "read_log.json")
    log = read_json_strict(log_path) if log_path.is_file() else {"read": [], "searches": []}

    drafts, groups, derrs = ([], {}, []) if skeleton else _load_drafts(work_str)
    dmap: dict[str, dict[str, Any]] = {}
    for d in drafts:
        qid = str(d.get("question_id") or "").strip()
        if qid:
            dmap[qid] = d

    qids = [q["question_id"] for q in idx["questions"]]
    # Suffix/number matching tolerance (Q1 <-> C01-Q1)
    for k in list(dmap):
        if k not in qids:
            k_dig = re.sub(r"\D", "", k)[-2:]
            cands = [q for q in qids if q.endswith(k) or k.endswith(q) or (k_dig and re.sub(r"\D", "", q)[-2:] == k_dig)]
            if len(cands) == 1 and cands[0] not in dmap:
                dmap[cands[0]] = dmap.pop(k)

    problems: list[str] = []
    advisories: list[str] = []
    repairs: list[str] = []
    stats = {
        "claims": 0, "evidence": 0, "verbatim": 0, "id_repaired": 0, "quote_repaired": 0,
        "quote_auto_attached": 0, "unverified": 0, "numbers_checked": 0, "numbers_untraced": 0,
        "numbers_quote_missing": 0, "absence_checks": 0, "conflicts_checked": 0,
    }
    answers_out: list[dict[str, Any]] = []
    csv_rows: list[dict[str, Any]] = []
    in_err = [w for w in idx["warnings"] if w.startswith("input_error")]

    for q in idx["questions"]:
        qid = q["question_id"]
        d = dmap.get(qid)
        if d is None:
            st = "input_error" if (in_err and not idx["paragraphs"]) else "partial"
            reason = ("material unreadable: " + "; ".join(in_err)) if st == "input_error" else "no draft written yet"
            answers_out.append({
                "question_id": qid,
                "question": q["question"],
                "status": st,
                "answer": f"未作答 ({reason})",
                "conditions": [],
                "claims": [],
                "unanswered_parts": [{"part": p["part"], "text": p["text"], "reason": reason} for p in q["parts"]],
                "not_reported": [],
                "conflicts": [],
            })
            if not skeleton and st != "input_error":
                problems.append(f"MISSING answer draft for {qid}")
            continue

        claims_out: list[dict[str, Any]] = []
        q_cited_pids: set[str] = set()

        for ci, c in enumerate(d.get("claims") or [], 1):
            if not isinstance(c, dict):
                continue
            stats["claims"] += 1
            text = str(c.get("text") or c.get("claim") or "").strip()
            basis = str(c.get("basis") or c.get("origin") or "").strip().lower()
            raw_kind = str(c.get("kind") or "").strip().lower()
            if not basis and re.search(r"(?:未报告|未提供|未给出|没有报告|未见|未进行|未评估|not reported|not provided|no data)", text, re.I):
                basis = "reader_inference"
            kind = raw_kind if raw_kind in ("reported", "inferred") else BASIS_TO_KIND.get(basis or raw_kind, "reported")
            if basis in BASIS_TO_KIND and BASIS_TO_KIND[basis] == "inferred":
                kind = "inferred"
            if not basis:
                basis = "reader_inference" if kind == "inferred" else "measured"

            # Combine direct evidence[] + compact refs[]
            raw_evs: list[dict[str, Any]] = [e for e in (c.get("evidence") or []) if isinstance(e, dict)]
            if isinstance(c.get("refs"), list) and c["refs"]:
                exp_evs, ref_errs = _expand_refs([str(r) for r in c["refs"]], groups, by)
                for re_err in ref_errs:
                    problems.append(f"REF {qid}-C{ci}: {re_err}")
                raw_evs.extend(exp_evs)

            ev_out: list[dict[str, Any]] = []
            seen_pair: set[tuple[str, str]] = set()
            for e in raw_evs:
                pid = str(e.get("paragraph_id") or e.get("id") or "").strip()
                qt = str(e.get("quote") or "").strip()
                if not qt and pid in by:
                    qt = by[pid]["text"][:280]
                if not qt or re.fullmatch(r"[\s|:\-—–=*_•·]+", qt):
                    stats["evidence"] += 1
                    stats["unverified"] += 1
                    problems.append(f"FAILED {qid}-C{ci}: empty or separator-only quote in {pid or '(none)'} (cite actual text/table row)")
                    ev_out.append({"paper_id": paper_id, "paragraph_id": pid, "quote": qt, "verified": "NOT_FOUND", "match_level": None})
                    continue
                rec, fix_note = _ground_across_corpus(pid, qt, by, paper_id)
                # Expand multi-fragment L4_elided into pure contiguous verbatim evidence items (100% literal substring safe)
                segs = rec.pop("_segments", None)
                recs_to_add = (
                    [{**rec, "quote": sg, "match_level": "L1_elided_part"} for sg in segs]
                    if isinstance(segs, list) and len(segs) >= 2
                    else [rec]
                )
                for r_item in recs_to_add:
                    dedup_k = (r_item["paragraph_id"], r_item["quote"])
                    if dedup_k in seen_pair:
                        continue
                    seen_pair.add(dedup_k)
                    stats["evidence"] += 1
                    v = r_item["verified"]
                    if v == "verbatim":
                        stats["verbatim"] += 1
                    elif v == "verbatim_id_repaired":
                        stats["id_repaired"] += 1
                        repairs.append(f"{qid}-C{ci}: {fix_note}")
                    elif v == "repaired_to_source":
                        stats["quote_repaired"] += 1
                        repairs.append(f"{qid}-C{ci}: {fix_note}")
                    else:
                        stats["unverified"] += 1
                        problems.append(f"FAILED {qid}-C{ci}: quote not found in {pid or '(none)'}: \"{qt[:90]}\"")
                    if r_item["paragraph_id"] in by:
                        q_cited_pids.add(r_item["paragraph_id"])
                    ev_out.append(r_item)

            claim_id = str(c.get("claim_id") or f"{qid}-C{len(claims_out) + 1}").strip()
            cl_obj: dict[str, Any] = {
                "claim_id": claim_id,
                "part": str(c.get("part") or "").strip() or None,
                "text": text,
                "kind": kind,
                "basis": basis,
                "evidence": ev_out,
            }

            # Zero-FP bilingual numeric tracing on reported claims (+ optional QUOTE auto-heal)
            if kind == "reported" and ev_out:
                para_bank: set[str] = set()
                quote_bank: set[str] = set()
                cited_pids_order: list[str] = []
                for e in ev_out:
                    ep = e["paragraph_id"]
                    if ep in by:
                        if ep not in cited_pids_order:
                            cited_pids_order.append(ep)
                        para_bank.update(source_number_bank(by[ep]["text"]))
                    quote_bank.update(source_number_bank(e.get("quote") or ""))
                claim_nums = extract_claim_numbers_zero_fp(text)
                untr: list[str] = []
                for n in claim_nums:
                    stats["numbers_checked"] += 1
                    if not claim_number_matches_bank(n, text, para_bank):
                        untr.append(n)
                if untr:
                    stats["numbers_untraced"] += len(untr)
                    cl_obj["untraced_numbers"] = untr
                    problems.append(
                        f"NUMBER {claim_id}: {', '.join(untr)} not in cited paragraph(s) "
                        f"[{', '.join(e['paragraph_id'] for e in ev_out)}]; cite the source paragraph or mark basis=reader_inference"
                    )
                else:
                    weak_q = [
                        n for n in claim_nums
                        if (("." in n) or len(n.lstrip("-")) >= 2)
                        and not claim_number_matches_bank(n, text, quote_bank)
                    ]
                    if weak_q and auto_quote:
                        healed_nums: list[str] = []
                        for wn in list(weak_q):
                            if claim_number_matches_bank(wn, text, quote_bank):
                                healed_nums.append(wn)
                                continue
                            for cpid in cited_pids_order:
                                span = _extract_verbatim_span_for_number(wn, text, by[cpid]["text"])
                                if span:
                                    dk = (cpid, span)
                                    if dk not in seen_pair:
                                        seen_pair.add(dk)
                                        ev_out.append({
                                            "paper_id": paper_id,
                                            "paragraph_id": cpid,
                                            "quote": span,
                                            "verified": "verbatim",
                                            "match_level": "L1_auto_num",
                                            "section": by[cpid].get("section"),
                                        })
                                        stats["evidence"] += 1
                                        stats["verbatim"] += 1
                                        stats["quote_auto_attached"] += 1
                                    quote_bank.update(source_number_bank(span))
                                    healed_nums.append(wn)
                                    break
                        if healed_nums:
                            repairs.append(f"AUTO_QUOTE {claim_id}: attached verbatim source span covering {', '.join(healed_nums)}")
                        weak_q = [
                            n for n in weak_q
                            if not claim_number_matches_bank(n, text, quote_bank)
                        ]
                    if weak_q:
                        stats["numbers_quote_missing"] += len(weak_q)
                        hint_s = ""
                        for cpid in cited_pids_order:
                            sp = _extract_verbatim_span_for_number(weak_q[0], text, by[cpid]["text"])
                            if sp:
                                hint_s = f' (hint in {cpid}: "{sp[:140]}")'
                                break
                        problems.append(
                            f"QUOTE {claim_id}: {', '.join(weak_q)} is in cited paragraph but absent from any quote{hint_s}; "
                            f"add the verbatim table row/sentence via patch_{qid}.json"
                        )

            # Epistemic attribution advisory: catch basis=measured on pure third-party citation prose
            # (strictly skips markdown table rows, table footnotes, and comparative baseline references)
            if basis == "measured" and ev_out:
                q_texts = [str(e.get("quote") or "") for e in ev_out if e.get("quote")]
                if q_texts and all(
                    "|" not in qt
                    and not _TABLE_FOOTNOTE_HEAD_RE.search(qt)
                    and not _COMPARE_BASELINE_CITE_RE.search(qt)
                    and _THIRD_PARTY_FINDING_PROSE_RE.search(qt)
                    and not _SELF_STUDY_CUE_RE.search(qt)
                    for qt in q_texts
                ):
                    advisories.append(
                        f"ATTRIBUTION {claim_id}: basis='measured' quotes third-party citation prose — verify whether basis should be 'cited_prior_work'"
                    )
                elif _ZH_SPECULATION_CUE_RE.search(text):
                    advisories.append(
                        f"ATTRIBUTION {claim_id}: basis='measured' uses author-speculation wording — verify whether basis should be 'author_interpretation'"
                    )

            # Deterministic directional polarity & inline arithmetic consistency checks
            for p_err in _check_polarity_inversions(text):
                problems.append(f"POLARITY {claim_id}: {p_err}")
            if basis == "reader_inference":
                for m_err in _check_inline_math(text):
                    problems.append(f"MATH {claim_id}: {m_err}")

            is_abs_claim = bool(
                re.search(
                    r"(?:未报告|未提及|未提供|未给出|未开展|未测试|未评估|未测定|未测量|未见|无相关|"
                    r"not\s+(?:reported|mentioned|provided|evaluated|measured|tested)|no\s+data)",
                    text,
                    re.I,
                )
            )
            has_nr_search = any(
                isinstance(nr, dict) and str(nr.get("searched") or nr.get("search") or "").strip()
                for nr in (d.get("not_reported") or [])
            )
            if kind == "reported" and not ev_out and idx["paragraphs"]:
                problems.append(f"NOEVIDENCE {claim_id}: reported claim has no evidence")
            elif kind == "inferred" and not ev_out and idx["paragraphs"]:
                problems.append(
                    f"NOEVIDENCE {claim_id}: inferred/absence claim has no evidence; attach the source/Methods/Limitations "
                    f"paragraph quote it derives from or that bounds what was measured (never leave evidence: [])"
                )
            elif is_abs_claim and not has_nr_search and not (q_cited_pids & limitation_set):
                advisories.append(
                    f"ABSENCE_UNSEARCHED {claim_id}: claim asserts absence without a paired not_reported[].searched regex"
                )

            claims_out.append(cl_obj)

        # Unanswered parts & absence regex re-execution
        unans_out: list[dict[str, Any]] = []
        for u in d.get("unanswered_parts") or []:
            if isinstance(u, dict):
                rec_u: dict[str, Any] = {
                    "part": u.get("part"),
                    "text": str(u.get("text") or u.get("item") or u.get("what") or "").strip(),
                    "reason": str(u.get("reason") or "").strip(),
                }
                pat = str(u.get("searched") or u.get("search") or "").strip()
                if pat:
                    rec_u["searched"] = pat
                    try:
                        rx = _smart_regex(pat)
                        hits = [k for k, x in by.items() if x["role"] != "references" and rx.search(x["text"])]
                        rec_u["search_hits"] = hits[:12]
                        stats["absence_checks"] += 1
                    except re.error:
                        rec_u["search_hits"] = "invalid_regex"
                unans_out.append(rec_u)
            elif isinstance(u, str) and u.strip():
                unans_out.append({"part": None, "text": u.strip(), "reason": ""})

        not_rep_out: list[dict[str, Any]] = []
        for nr in d.get("not_reported") or []:
            if isinstance(nr, dict):
                rec_nr: dict[str, Any] = {
                    "part": nr.get("part"),
                    "item": str(nr.get("item") or nr.get("text") or "").strip(),
                    "searched": str(nr.get("searched") or nr.get("search") or "").strip(),
                }
                if rec_nr["searched"]:
                    if re.fullmatch(r"\d{1,2}", rec_nr["searched"]):
                        advisories.append(
                            f"REGEX_NOISE {qid}({rec_nr['part'] or '-'}): bare short digit regex /{rec_nr['searched']}/ — pair with unit or keyword"
                        )
                    try:
                        rx = _smart_regex(rec_nr["searched"])
                        hits = [k for k, x in by.items() if x["role"] != "references" and rx.search(x["text"])]
                        rec_nr["search_hits"] = hits[:12]
                        stats["absence_checks"] += 1
                        non_lim_hits = [h for h in hits if h not in limitation_set and h not in q_cited_pids]
                        if non_lim_hits:
                            advisories.append(
                                f"ABSENCE_HIT {qid}({rec_nr['part'] or '-'}): not_reported regex /{rec_nr['searched']}/ "
                                f"matched uncited non-limitation body {non_lim_hits[:5]} — double-check before claiming absent"
                            )
                    except re.error:
                        rec_nr["search_hits"] = "invalid_regex"
                not_rep_out.append(rec_nr)

        # Sub-question part coverage check
        covered_parts = (
            {c["part"] for c in claims_out if c.get("part")}
            | {u["part"] for u in unans_out if u.get("part")}
            | {n["part"] for n in not_rep_out if n.get("part")}
        )
        missing_parts = (
            [p for p in q["parts"] if p["part"] not in covered_parts]
            if len(q["parts"]) > 1
            else ([] if (claims_out or unans_out or not_rep_out) else q["parts"])
        )
        for mp in missing_parts:
            problems.append(f"PART {qid}({mp['part']}): no claim, not_reported, or unanswered_parts entry for '{mp['text'][:55]}'")

        # Dual-side conflicts verification
        conflicts_out: list[dict[str, Any]] = []
        conflict_pids: set[str] = set()
        for cf in d.get("conflicts") or []:
            if not isinstance(cf, dict):
                continue
            stats["conflicts_checked"] += 1
            res_txt = str(cf.get("resolution") or cf.get("note") or "").strip()
            cf_rec: dict[str, Any] = {
                "what": str(cf.get("what") or cf.get("item") or "").strip(),
                "resolution": res_txt,
            }
            for p_err in _check_polarity_inversions(res_txt):
                problems.append(f"POLARITY {qid} conflict.resolution: {p_err}")
            for m_err in _check_inline_math(res_txt):
                advisories.append(f"MATH {qid} conflict.resolution: {m_err}")
            for side in ("a", "b"):
                s_obj = cf.get(side)
                if isinstance(s_obj, dict):
                    spid = str(s_obj.get("paragraph_id") or "").strip()
                    sqt = str(s_obj.get("quote") or "").strip()
                    g_rec, g_fix = _ground_across_corpus(spid, sqt, by, paper_id)
                    segs = g_rec.pop("_segments", None)
                    if segs and len(segs) == 1:
                        g_rec["quote"] = segs[0]
                    cf_rec[side] = g_rec
                    if g_rec.get("paragraph_id"):
                        conflict_pids.add(g_rec["paragraph_id"])
                    if g_fix:
                        repairs.append(f"{qid} conflict.{side}: {g_fix}")
                    if g_rec["verified"] == "NOT_FOUND":
                        problems.append(f"FAILED {qid} conflict.{side}: quote not in {spid or '(none)'}")
                    elif g_rec.get("match_level") == "L5_fuzzy":
                        advisories.append(f"CONFLICT_FUZZY {qid} conflict.{side}: fuzzy-repaired in {g_rec.get('paragraph_id')} — verify operative clause intact")
            conflicts_out.append(cf_rec)

        # Bi-directional Table <-> Footnote & Erratum advisory
        for tpid, note_pids in tn_links.items():
            if tpid in q_cited_pids:
                miss_n = [np for np in note_pids if np not in q_cited_pids]
                if miss_n:
                    advisories.append(f"PAIR {qid}: cited table {tpid} without linked footnote/note {miss_n}")
            elif any(np in q_cited_pids for np in note_pids) and tpid not in q_cited_pids:
                advisories.append(f"PAIR {qid}: cited footnote without paired table {tpid}")
        if errata_set and q_cited_pids and not (q_cited_pids & errata_set):
            # Only advise if any cited paragraph shares a table number with an erratum
            for epid in errata_set:
                em = _TABLE_ID_RE.search(by[epid]["text"]) if epid in by else None
                if em:
                    tnum = em.group(1).lower()
                    if any(em2 and em2.group(1).lower() == tnum for p in q_cited_pids for em2 in [_TABLE_ID_RE.search(by[p]["text"])]):
                        advisories.append(f"PAIR {qid}: cited Table {em.group(1)} without linked erratum {epid}")

        # Honest status reconciliation
        raw_st = str(d.get("status") or "").strip().lower()
        st = STATUS_ALIASES.get(raw_st) or ("answered" if claims_out else "insufficient_evidence")
        status_notes: list[str] = []
        if st == "answered" and (unans_out or missing_parts):
            st = "partial"
            status_notes.append("lowered to partial: unanswered or missing sub-parts")
        if st == "answered" and any(e.get("verified") == "NOT_FOUND" for c in claims_out for e in c["evidence"]):
            st = "partial"
            status_notes.append("lowered to partial: unverified evidence quote")
        if st in ("answered", "partial") and not claims_out and not not_rep_out:
            st = "insufficient_evidence"
            status_notes.append("lowered to insufficient_evidence: no claims")
        if st in ("partial", "insufficient_evidence") and not unans_out and not not_rep_out:
            unans_out.append({"part": None, "text": "Unspecified gap", "reason": "; ".join(status_notes) or "incomplete evidence"})

        # UNANSWERED_SYNC: on partial questions, ensure researched not_reported items are reflected in unanswered_parts[]
        if st == "partial" and not_rep_out:
            unans_parts = {u.get("part") for u in unans_out if u.get("part")}
            if not unans_out:
                problems.append(
                    f"UNANSWERED_SYNC {qid}: status=partial has {len(not_rep_out)} not_reported item(s) but unanswered_parts[] is empty — itemize each missing ask in unanswered_parts[]"
                )
            else:
                missing_nr_parts = sorted({str(nr.get("part")) for nr in not_rep_out if nr.get("part") and nr.get("part") not in unans_parts})
                if missing_nr_parts and len(unans_out) < len(not_rep_out):
                    problems.append(
                        f"UNANSWERED_SYNC {qid}: not_reported part(s) {missing_nr_parts} missing from unanswered_parts[] — itemize each missing ask separately"
                    )
                elif len(unans_out) < len(not_rep_out):
                    advisories.append(
                        f"UNANSWERED_SYNC {qid}: {len(not_rep_out)} not_reported items vs {len(unans_out)} unanswered_parts — verify distinct gaps were not merged"
                    )

        # CITE_PARITY: ensure explicit paragraph IDs (and tables) cited in answer/conditions appear in this question's own evidence[]
        ans_text_clean = str(d.get("answer") or "").strip()
        conds_clean = [str(x).strip() for x in (d.get("conditions") or []) if str(x).strip()]
        q_all_cited = q_cited_pids | conflict_pids
        prose_blob = ans_text_clean + "\n" + "\n".join(conds_clean)
        mentioned_pids: list[str] = []
        for pm in re.finditer(r"\b((?:P|S|T|F|Para|Sec)\d+[A-Za-z]?)\b", prose_blob):
            pid = pm.group(1)
            before_pid = prose_blob[max(0, pm.start() - 16) : pm.start()]
            after_pid = prose_blob[pm.end() : min(len(prose_blob), pm.end() + 20)]
            if re.search(
                r"(?:未在|不含|并非|未见于|不在|[–—\-~]|\.\.|至|到|Degussa|Evonik|Aeroxide|macro[- ]?|micro[- ]?|weighted[- ]?|宏|微)\s*$",
                before_pid,
                re.I,
            ):
                continue
            if re.match(
                r"^\s*(?:[–—\-~]|\.\.|至|到|(?:\(\s*)?TiO2|HT\b|DM\b|-?\s*score\b|分数|得分|值|[:=]\s*(?:0?\.\d|\d+(?:\.\d+)?\s*%))",
                after_pid,
                re.I,
            ):
                continue
            if pid in by and by[pid]["role"] != "references" and pid not in mentioned_pids:
                mentioned_pids.append(pid)
        uncited_pids = [pid for pid in mentioned_pids if pid not in q_all_cited]
        if uncited_pids and claims_out:
            problems.append(
                f"CITE_PARITY {qid}: answer/conditions cite {uncited_pids[:4]} not present in {qid}'s claims[].evidence[] — attach verbatim quote(s) inside {qid}"
            )
        tmap = watchlist.get("table_map") if isinstance(watchlist.get("table_map"), dict) else {}
        if tmap and claims_out:
            for tm in _TABLE_ID_RE.finditer(prose_blob):
                tpid = tmap.get(tm.group(1).lower())
                if tpid and tpid not in q_all_cited:
                    advisories.append(
                        f"CITE_PARITY {qid}: prose mentions Table {tm.group(1)} ({tpid}) absent from {qid}'s claims[].evidence[]"
                    )
                    break

        ans_rec: dict[str, Any] = {
            "question_id": qid,
            "question": q["question"],
            "status": st,
            "answer": ans_text_clean,
            "conditions": conds_clean,
            "claims": claims_out,
            "unanswered_parts": unans_out,
            "not_reported": not_rep_out,
            "conflicts": conflicts_out,
        }
        if status_notes:
            ans_rec["status_note"] = "; ".join(status_notes)
        answers_out.append(ans_rec)

        # Emit CSV rows AFTER status reconciliation so evidence-links.csv always matches result.json status
        for cl_obj in claims_out:
            for e in cl_obj.get("evidence") or []:
                csv_rows.append({
                    "question_id": qid, "status": st, "claim_id": cl_obj["claim_id"],
                    "part": cl_obj["part"], "kind": cl_obj["kind"], "basis": cl_obj["basis"],
                    "claim_text": cl_obj["text"], "paper_id": e["paper_id"],
                    "paragraph_id": e["paragraph_id"], "quote": e["quote"],
                    "verified": e["verified"], "match_level": e.get("match_level"),
                })

    for k in dmap:
        if k not in qids:
            problems.append(f"UNKNOWN question_id in drafts: {k} (expected: {', '.join(qids)})")
    for de in derrs:
        problems.append(f"DRAFT {de}")

    # Honest coverage built strictly from read_log.json
    read_set = set(log.get("read") or [])
    sec_buckets: dict[str, dict[str, Any]] = {}
    for u in idx["paragraphs"]:
        sk = u.get("section") or "(no section)"
        b = sec_buckets.setdefault(sk, {"section": sk, "role": u["role"], "ids": [], "read": 0})
        b["ids"].append(u["id"])
        if u["id"] in read_set:
            b["read"] += 1

    sec_read, sec_part, sec_unread = [], [], []
    for b in sec_buckets.values():
        row: dict[str, Any] = {
            "section": b["section"],
            "paragraphs": f"{b['ids'][0]}..{b['ids'][-1]}" if len(b["ids"]) > 1 else b["ids"][0],
            "read": b["read"],
            "total": len(b["ids"]),
        }
        if b["read"] == len(b["ids"]):
            sec_read.append(row)
        elif b["read"] > 0:
            sec_part.append(row)
        else:
            row["reason"] = (
                "bibliographic references: excluded from sequential reading; searchable via grep"
                if b["role"] == "references"
                else (
                    "back matter: not required for questions"
                    if b["role"] == "back_matter"
                    else "not read sequentially within budget; searchable via grep"
                )
            )
            sec_unread.append(row)

    n_body = sum(1 for u in idx["paragraphs"] if u["role"] != "references")
    r_body = sum(1 for u in idx["paragraphs"] if u["role"] != "references" and u["id"] in read_set)
    coverage = {
        "read_sections": sec_read,
        "partially_read_sections": sec_part,
        "unread_sections": sec_unread,
        "paragraphs_read": f"{r_body}/{n_body} non-reference paragraphs",
        "keyword_searches": [{"pattern": s.get("pattern"), "hits": s.get("hits")} for s in (log.get("searches") or [])][-30:],
        "method": "computed from actual litqa.py read/show/grep execution log",
        "material_warnings": idx["warnings"],
    }

    sts = [a["status"] for a in answers_out]
    if not answers_out:
        overall = "input_error"
    elif all(s == "answered" for s in sts):
        overall = "answered"
    elif all(s == "input_error" for s in sts):
        overall = "input_error"
    elif all(s == "insufficient_evidence" for s in sts):
        overall = "insufficient_evidence"
    else:
        overall = "partial"
    if skeleton:
        overall = "input_error" if (in_err and not idx["paragraphs"]) else "partial"

    flat_claims: list[dict[str, Any]] = []
    uncertainties: list[dict[str, Any]] = []
    for a in answers_out:
        for c in a["claims"]:
            flat_claims.append({
                "claim_id": c["claim_id"],
                "question_id": a["question_id"],
                "part": c.get("part"),
                "text": c["text"],
                "kind": c["kind"],
                "basis": c["basis"],
                "source_id": paper_id,
                "location": list(dict.fromkeys(e["paragraph_id"] for e in c["evidence"])),
                "evidence": c["evidence"],
            })
        for u in a["unanswered_parts"]:
            uncertainties.append({"type": "unanswered", "question_id": a["question_id"], "part": u.get("part"), "item": u.get("text"), "reason": u.get("reason")})
        for n in a["not_reported"]:
            uncertainties.append({"type": "not_reported", "question_id": a["question_id"], "part": n.get("part"), "item": n.get("item"), "searched": n.get("searched"), "search_hits": n.get("search_hits")})
        for cf in a["conflicts"]:
            uncertainties.append({"type": "conflict", "question_id": a["question_id"], "item": cf.get("what"), "a": cf.get("a"), "b": cf.get("b"), "resolution": cf.get("resolution")})
    for w in idx["warnings"]:
        uncertainties.append({"type": "material", "item": w})

    # Recursive placeholder scan on drafted answers (exempting verbatim quotes)
    if not skeleton:
        for ph in scan_placeholders(answers_out):
            problems.append(f"PLACEHOLDER {ph}")

    artifacts = ["result.json", "answers.md", "evidence_check.json", "evidence-links.csv"]
    verification = {
        "evidence_items": stats["evidence"],
        "verbatim": stats["verbatim"],
        "id_repaired": stats["id_repaired"],
        "quote_repaired": stats["quote_repaired"],
        "quote_auto_attached": stats["quote_auto_attached"],
        "unverified": stats["unverified"],
        "numbers_checked": stats["numbers_checked"],
        "numbers_untraced": stats["numbers_untraced"],
        "numbers_quote_missing": stats["numbers_quote_missing"],
        "absence_checks": stats["absence_checks"],
        "conflicts_checked": stats["conflicts_checked"],
        "open_problems": len(problems),
        "advisories": len(advisories),
    }

    raw_result: dict[str, Any] = {
        "case_id": idx["case_id"],
        "paper_id": idx["paper_id"],
        "material_version": idx["material_version"],
        "status": overall,
        "answers": answers_out,
        "coverage": coverage,
        "result": {
            "answers": [{"question_id": a["question_id"], "status": a["status"], "answer": a["answer"]} for a in answers_out]
        },
        "claims": flat_claims,
        "uncertainties": uncertainties,
        "verification": verification,
        "provenance": {
            "skill": f"literature-qa {VERSION}",
            "material_files": idx["material_files"],
            "material_hashes": idx.get("material_hashes") or {},
            "source_title": idx.get("title"),
            "doi": idx.get("doi"),
            "note": (
                "early skeleton written by litqa prep; replaced upon litqa final"
                if skeleton
                else "answers grounded exclusively in supplied material; quotes machine-verified"
            ),
        },
        "artifacts": artifacts,
    }

    final_result = adapt_result_to_contract(raw_result, idx.get("case_obj"))
    out_dir = pathlib.Path(out_str)
    out_dir.mkdir(parents=True, exist_ok=True)
    res_path = out_dir / "result.json"

    # Always write clean, human- and evaluator-readable multi-line JSON (never 1-line minified)
    write_indent: int = 1

    # Monotonic atomic best-checkpoint guard: never clobber a cleaner output with a broken/regressed draft
    drafted_q_cnt = sum(1 for q in qids if q in dmap)
    regressed_guard = False
    best_dir = _wpath(work_str, "best_checkpoint")
    best_meta_p = best_dir / "meta.json"
    cur_rank = (drafted_q_cnt, -len(derrs), -stats["unverified"], -len(problems))
    if not skeleton and not force_write and best_meta_p.is_file() and res_path.is_file():
        try:
            bm = read_json_strict(best_meta_p)
            prev_drafted = int(bm.get("drafted_q_cnt", 0))
            prev_derrs = int(bm.get("derrs", 0))
            if (len(derrs) > prev_derrs) or (drafted_q_cnt < prev_drafted):
                regressed_guard = True
        except Exception:
            pass

    if skeleton:
        write_early_checkpoint(res_path, _wpath(work_str), final_result)
    elif not regressed_guard:
        write_json_atomic(res_path, final_result, indent=write_indent)
        clear_checkpoint_marker(_wpath(work_str))
        # Record monotonic best snapshot
        prev_rank = None
        if best_meta_p.is_file():
            try:
                bm = read_json_strict(best_meta_p)
                prev_rank = tuple(bm.get("rank") or ())
            except Exception:
                prev_rank = None
        if prev_rank is None or cur_rank >= prev_rank:
            best_dir.mkdir(parents=True, exist_ok=True)
            write_json_atomic(best_dir / "result.json", final_result, indent=write_indent)
            write_json_atomic(best_meta_p, {"drafted_q_cnt": drafted_q_cnt, "derrs": len(derrs), "rank": list(cur_rank)}, indent=1)

    # Legacy contract mirror: /app/answers.json (parent of output dir)
    legacy_path = out_dir.resolve().parent / "answers.json"
    legacy_written = False
    try:
        if not regressed_guard and (not skeleton or not legacy_path.exists()):
            write_json_atomic(legacy_path, final_result, indent=write_indent)
        legacy_written = True
    except OSError:
        legacy_written = False

    contract_errs = [] if (skeleton or regressed_guard) else validate_contract_file(res_path, idx.get("case_obj"), _wpath(work_str))
    for ce in contract_errs:
        problems.append(f"CONTRACT {ce}")
    if contract_errs and not skeleton and not regressed_guard and "verification" in final_result and isinstance(final_result["verification"], dict):
        final_result["verification"]["open_problems"] = len(problems)
        raw_result["verification"]["open_problems"] = len(problems)
        write_json_atomic(res_path, final_result, indent=write_indent)
        if legacy_written:
            try:
                write_json_atomic(legacy_path, final_result, indent=write_indent)
            except OSError:
                pass

    check_obj: dict[str, Any] = {
        "skill": "literature-qa",
        "version": VERSION,
        "case_id": idx["case_id"],
        "paper_id": idx["paper_id"],
        "status": overall,
        "per_question_status": {a["question_id"]: a["status"] for a in answers_out},
        "paragraphs_read": coverage["paragraphs_read"],
        "elapsed_s": _elapsed_s(work_str),
        "stats": stats,
        "problems": problems,
        "advisories": advisories,
        "repairs": repairs,
        "contract_errors": contract_errs,
    }
    if regressed_guard:
        check_obj["monotonic_guard_preserved"] = True
    write_json_atomic(out_dir / "evidence_check.json", check_obj, indent=2)

    if not skeleton and not regressed_guard:
        _write_answers_md(out_dir, raw_result, idx, check_obj)
        _write_evidence_csv(out_dir, csv_rows)

    if not quiet:
        st_str = ", ".join(f"{a['question_id']}={a['status']}" for a in answers_out)
        print(f"litqa final: status={overall} ({st_str})")
        print(
            f"evidence: {stats['evidence']} total ({stats['verbatim']} verbatim, "
            f"{stats['id_repaired']} id-repaired, {stats['quote_repaired']} quote-repaired, "
            f"{stats['quote_auto_attached']} auto-num, {stats['unverified']} NOT_FOUND) | "
            f"numbers: {stats['numbers_checked']} checked, {stats['numbers_untraced']} untraced, "
            f"{stats['numbers_quote_missing']} quote-missing | "
            f"absence_checks: {stats['absence_checks']}"
        )
        print(f"coverage: {coverage['paragraphs_read']}")
        if regressed_guard:
            print("GUARD: draft error/regression detected — preserved cleaner /app/output/result.json from best_checkpoint!")
        for rep in repairs[:10]:
            print(f"REPAIRED {rep}")
        missing_probs = [p for p in problems if p.startswith("MISSING answer draft for ")]
        draft_probs = [p for p in problems if not p.startswith("MISSING answer draft for ")]
        show_probs = draft_probs if (0 < drafted_q_cnt < len(qids) and not strict) else problems
        for prob in show_probs[:25]:
            print(prob)
        if len(show_probs) > 25:
            print(f"... ({len(show_probs) - 25} more problems in evidence_check.json)")
        for adv in advisories[:6]:
            print(f"ADVISORY {adv}")
        if not problems:
            res_sz = res_path.stat().st_size if res_path.is_file() else 0
            q_brief = ", ".join(f"{a['question_id']}={a['status']}({len(a.get('claims') or [])}c)" for a in answers_out)
            sync_note = f"synced {legacy_path}" if legacy_written else "primary only"
            print(f"RECEIPT: result.json={res_sz}B ({sync_note}) | {q_brief} | 0 problems, {len(advisories)} advisories")
            if advisories:
                print(f"DONE ({len(advisories)} advisory note(s) above; fix only if genuine missed footnote or wrong basis, else STOP NOW — no extra ls/python checks — and write your complete structured Chinese answer)")
            else:
                print("DONE — all deliverables written & verified. STOP NOW (do NOT run extra ls/python checks) and write your complete structured Chinese answer.")
        elif 0 < drafted_q_cnt < len(qids) and not strict:
            rem_q = [q for q in qids if q not in dmap]
            if not draft_probs:
                print(f"PROGRESS {drafted_q_cnt}/{len(qids)} drafted & CLEAN! Write next draft ({', '.join(rem_q)}) + run `final`.")
            else:
                print(f"PROGRESS {drafted_q_cnt}/{len(qids)}: fix {len(draft_probs)} issue(s) above (or patch_<qid>.json), then write {', '.join(rem_q)}.")
        else:
            print(
                f"FIX {len(problems)} problem(s) above (edit ans_*.json or write patch_<qid>.json, e.g. "
                '{"question_id":"Q1","replace_claims":{"Q1-C1":{"evidence":[...]}}}) and re-run `final` (max 2 loops)'
            )
        wrote_list = f"{res_path}, {out_dir / 'answers.md'}, {out_dir / 'evidence_check.json'}, {out_dir / 'evidence-links.csv'}"
        if legacy_written:
            wrote_list += f", {legacy_path}"
        print(f"{_clock_line(work_str, idx)} | wrote: {wrote_list}")

    return 1 if (strict and (problems or contract_errs)) else 0


def cmd_final(args: list[str]) -> int:
    work_str, out_str, strict, auto_quote, force_write = _default_work(), _default_out(), False, False, False
    i = 0
    while i < len(args):
        if args[i] == "--work" and i + 1 < len(args):
            work_str = args[i + 1]; i += 2
        elif args[i] in ("--out", "--output") and i + 1 < len(args):
            out_str = args[i + 1]; i += 2
        elif args[i] == "--strict":
            strict = True; i += 1
        elif args[i] == "--auto-quote":
            auto_quote = True; i += 1
        elif args[i] == "--no-auto-quote":
            auto_quote = False; i += 1
        elif args[i] == "--force":
            force_write = True; i += 1
        else:
            i += 1
    return _finalize(work_str, out_str, skeleton=False, quiet=False, strict=strict, auto_quote=auto_quote, force_write=force_write)


def cmd_check(args: list[str]) -> int:
    work_str, out_str, res_override = _default_work(), _default_out(), None
    i = 0
    while i < len(args):
        if args[i] == "--work" and i + 1 < len(args):
            work_str = args[i + 1]; i += 2
        elif args[i] in ("--out", "--output") and i + 1 < len(args):
            out_str = args[i + 1]; i += 2
        elif args[i] == "--result" and i + 1 < len(args):
            res_override = args[i + 1]; i += 2
        else:
            i += 1
    idx = _need_index(work_str)
    rp = pathlib.Path(res_override) if res_override else (pathlib.Path(out_str) / "result.json")
    errs = validate_contract_file(rp, idx.get("case_obj"), _wpath(work_str))
    res: dict[str, Any] = {}
    if rp.is_file():
        try:
            parsed = read_json_strict(rp)
            if isinstance(parsed, dict):
                res = parsed
        except Exception:
            res = {}
    by = {u["id"]: u for u in idx["paragraphs"]}
    expected_qids = [q["question_id"] for q in idx["questions"]]
    got_qids = [a.get("question_id") for a in (res.get("answers") or []) if isinstance(a, dict)]
    for eq in expected_qids:
        if eq not in got_qids:
            errs.append(f"missing question_id {eq!r}")
    _VALID_ST = {"answered", "partial", "insufficient_evidence", "input_error"}
    _VALID_KIND = {"reported", "inferred"}
    for a in res.get("answers") or []:
        if not isinstance(a, dict):
            continue
        qid = a.get("question_id")
        if a.get("status") not in _VALID_ST:
            errs.append(f"{qid}: invalid status {a.get('status')!r}")
        for c in a.get("claims") or []:
            if not isinstance(c, dict):
                errs.append(f"{qid}: non-object claim entry")
                continue
            if c.get("kind") not in _VALID_KIND:
                errs.append(f"{c.get('claim_id')}: invalid kind {c.get('kind')!r}")
            for e in c.get("evidence") or []:
                if not isinstance(e, dict):
                    errs.append(f"{c.get('claim_id')}: non-object evidence entry")
                    continue
                pid = str(e.get("paragraph_id") or "")
                qt = str(e.get("quote") or "")
                if pid not in by or not ground_quote_in_paragraph(qt, by[pid]["text"])["matched"]:
                    errs.append(f"{c.get('claim_id')}: quote unverified in {pid!r}")
        for cf in a.get("conflicts") or []:
            if not isinstance(cf, dict):
                continue
            for side in ("a", "b"):
                s_obj = cf.get(side)
                if isinstance(s_obj, dict):
                    spid = str(s_obj.get("paragraph_id") or "")
                    sqt = str(s_obj.get("quote") or "")
                    if spid not in by or not ground_quote_in_paragraph(sqt, by[spid]["text"])["matched"]:
                        errs.append(f"{qid} conflict.{side}: quote unverified in {spid!r}")
    print(f"CHECK {'PASS' if not errs else 'FAIL'} | file={rp} | errors={len(errs)}")
    for e in errs[:20]:
        print(f"  ERROR: {e}")
    return 1 if errs else 0


def main() -> int:
    configure_stdio()
    if len(sys.argv) < 2:
        print(__doc__)
        return 0
    cmd, rest = sys.argv[1], sys.argv[2:]
    try:
        if cmd == "prep":
            return cmd_prep(rest)
        if cmd == "read":
            return cmd_read(rest)
        if cmd == "show":
            return cmd_show(rest)
        if cmd == "grep":
            return cmd_grep(rest)
        if cmd == "scan":
            return cmd_scan(rest)
        if cmd == "template":
            return cmd_template(rest)
        if cmd == "final":
            return cmd_final(rest)
        if cmd == "check":
            return cmd_check(rest)
        print(__doc__)
        return 1
    except BrokenPipeError:
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
