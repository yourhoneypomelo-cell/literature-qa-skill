"""Universal Reading 04 case loader with verbatim sentence-span indexing.

Zero external dependencies (Python 3.12 stdlib only). Preserves exact original
ID types (str/int), exact document and question order, and guarantees verbatim
substring slicing via character offsets on the original paragraph text.
"""

import hashlib
import json
import math
import re
import sys
from pathlib import Path

sys.dont_write_bytecode = True


_IDS = {
    "paragraph": ("paragraph_id", "pid", "id"),
    "question": ("question_id", "qid", "id"),
}
_EXTRA_IDS = (
    "paragraph_id", "pid", "table_id", "figure_id", "caption_id",
    "footnote_id", "erratum_id", "correction_id", "ref_id",
    "reference_id", "appendix_id", "note_id", "id",
)
_TEXT = {
    "paragraph": ("text", "paragraph_text", "paragraph", "content", "table_text", "body"),
    "question": ("question", "question_zh", "question_text", "text", "prompt"),
}
_EXTRA_FALLBACK_TEXT = ("caption", "note", "description", "markdown", "citation", "entry")
_QUESTION_DETAILS = (
    "parts", "subparts", "subquestions", "sub_questions", "subitems",
    "instructions", "constraints", "requirements",
)
_INSTRUCTIONS = (
    "task", "task_instruction", "task_instructions", "instructions", "task_description",
)
_POINTERS = {"$ref", "path", "file", "file_path", "url", "href"}
_COLLECTIONS = ("paragraphs", "sections", "subsections")
_EXTRA_COLLECTIONS = (
    "abstract", "tables", "figures", "captions", "footnotes",
    "errata", "corrections", "references", "appendices",
)
_EXTRA_SECTION_LABELS = {
    "abstract": "Abstract",
    "tables": "Tables",
    "figures": "Figures",
    "captions": "Captions",
    "footnotes": "Footnotes",
    "errata": "Errata",
    "corrections": "Corrections",
    "references": "References",
    "appendices": "Appendices",
}
_HEADINGS = ("section", "section_title", "section_name", "title", "heading", "name", "section_id")
_OUTPUT_PATH_KEYS = ("output_path", "output_file", "result_path", "target_path", "path", "file")

# Punctuation or brackets distinguish printed labels from inline measurements.
_NUMBERED = r"(?:[A-Za-z][A-Za-z0-9_-]*)?[0-9]+(?:[._-][A-Za-z0-9]+)*(?:\([A-Za-z0-9]+\))?[A-Za-z]?"
_LABEL = re.compile(
    rf"^[ \t]*(?:\[({_NUMBERED})\]|【({_NUMBERED})】|\(({_NUMBERED})\)|（({_NUMBERED})）|"
    rf"({_NUMBERED})(?:[:：、)）]|\.(?=\s|$|[\u3400-\u9fff]))|([PQ][0-9]+)(?=[ \t]))[ \t]*",
    re.MULTILINE,
)
_OUTPUT_PATH_RE = re.compile(
    r"(/(?:app|output|workspace|results?|data|tmp)/[A-Za-z0-9._/\-]+\.json)\b"
)

# Sentence/row segmentation patterns (exact offset preserving).
_MAX_SPAN_CHARS = 600
_SPACE_RE = re.compile(r"\s+")
_SENTENCE_END = re.compile(r"""[.!?。！？]["')\]”’]*(?=\s|$)""")
_ABBREVIATION = re.compile(
    r"(?:\b(?:figs?|eqs?|refs?|secs?|tabs?|nos?|dr|prof|mr|mrs|ms|vs|cf|ca|approx|"
    r"etc|vol|pp?|resp|e\.g|i\.e|et al|w\.r\.t|ph\.d)|(?:[a-z]\.)+[a-z])\.$",
    re.IGNORECASE,
)
_CAPTION_PREFIX = re.compile(
    r"^(?:table|tab\.?|fig\.?|figure|panel|scheme|equation|eq\.?|note|appendix|section|sec\.?)"
    r"\s+[A-Za-z0-9().,\-]+\.$",
    re.IGNORECASE,
)
_TABLE_SECTION = re.compile(r"\btables?\b|表", re.IGNORECASE)
_TABLE_PID = re.compile(r"^(?:T|Tab(?:le)?)\d", re.IGNORECASE)
_REF_SECTION = re.compile(r"^\s*(?:references?|bibliography|参考文献)\s*$", re.IGNORECASE)
_COLUMN = re.compile(r"[|│\t]|\S {2,}\S")
_LIST_BULLET = re.compile(r"^[ \t]*(?:[-*•▪]|\(\d+\)|\[\d+\]|\d+[.)])\s+")
_NUMBER_SPAN = re.compile(
    r"(?<![A-Za-z0-9_.])[+\-−]?(?:(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?|\.\d+)(?:[eE][+\-−]?\d+)?"
)


def _unique_object(pairs):
    obj = {}
    for key, value in pairs:
        if key in obj:
            raise ValueError(f"duplicate JSON key {key!r} in the same object")
        obj[key] = value
    return obj


def _invalid_constant(name):
    raise ValueError(f"invalid JSON number {name!r}")


def _fields(obj, path, names):
    return [(f"{path}.{name}", obj[name]) for name in names if name in obj]


def _identifier(name, path, declarations):
    if not declarations:
        raise ValueError(f"{path}: missing {name}")
    first_path, first = declarations[0]
    for field, value in declarations:
        valid = (isinstance(value, str) and bool(value.strip())) or type(value) is int
        if name == "material_version" and isinstance(value, float):
            valid = math.isfinite(value)
        if not valid:
            raise ValueError(f"{field}: invalid {name} {value!r}")
        if type(value) is not type(first) or value != first:
            raise ValueError(f"conflicting {name}: {first_path}={first!r}, {field}={value!r}")
    return first


def _case_ids(cases, papers):
    declarations = {key: [] for key in ("case_id", "paper_id", "material_version")}
    for path, obj in cases + papers:
        for key, values in declarations.items():
            values.extend(_fields(obj, path, (key,)))
            if isinstance(obj.get("metadata"), dict):
                values.extend(_fields(obj["metadata"], path + ".metadata", (key,)))
    for path, obj in cases:
        declarations["case_id"].extend(_fields(obj, path, ("id",)))
    for path, obj in papers:
        declarations["paper_id"].extend(_fields(obj, path, ("id",)))
        declarations["material_version"].extend(_fields(obj, path, ("version",)))
    return {key: _identifier(key, "$", values) for key, values in declarations.items()}


def _labelled(text, path, kind, block, strict=True):
    first = _LABEL.search(text)
    if first is None or text[:first.start()].strip():
        if strict:
            raise ValueError(f"{path}: missing {kind}_id on unlabelled text")
        return
    label = next(group for group in first.groups() if group is not None)
    start = first.end()
    if block:
        for match in _LABEL.finditer(text, start):
            following = next(group for group in match.groups() if group is not None)
            # Numbered subparts within Q-labelled questions remain part of the question.
            if following[0].isdigit() != label[0].isdigit():
                continue
            yield label, text[start:match.start()].rstrip("\r\n")
            label, start = following, match.end()
    yield label, text[start:]


def _entries(value, path, kind, extra=False):
    """Yield (location, explicit_key_or_printed_label, item)."""
    id_keys = _EXTRA_IDS if extra else _IDS[kind]
    text_keys = (*_TEXT[kind], *_EXTRA_FALLBACK_TEXT) if extra else _TEXT[kind]
    if isinstance(value, list):
        entries = [(f"{path}[{i}]", None, item) for i, item in enumerate(value)]
    elif isinstance(value, dict):
        markers = (*id_keys, *text_keys, "section", *_COLLECTIONS, *_POINTERS)
        if any(key in value for key in markers):
            entries = [(path, None, value)]
        else:
            entries = [(f"{path}[{key!r}]", key, item) for key, item in value.items()]
    else:
        entries = [(path, None, value)]

    for location, key, item in entries:
        if key is None and isinstance(item, str) and item.strip():
            labelled = list(_labelled(item, location, kind, block=isinstance(value, str), strict=not extra))
            if labelled:
                for label, body in labelled:
                    yield location, label, body
            else:
                # Unlabelled string in an extra collection: yield with key=None so caller logs issue.
                yield location, None, item
        else:
            yield location, key, item


def _extract_text(item, path, kind, extra=False):
    if isinstance(item, str):
        return item if item.strip() else None
    if not isinstance(item, dict):
        return None
    primary = [
        (field, text)
        for field, text in _fields(item, path, _TEXT[kind])
        if isinstance(text, str) and text.strip()
    ]
    if primary:
        if any(text != primary[0][1] for _, text in primary[1:]):
            fields = ", ".join(field for field, _ in primary)
            raise ValueError(f"{path}: conflicting {kind} text fields: {fields}")
        return primary[0][1]
    if extra:
        for field, text in _fields(item, path, _EXTRA_FALLBACK_TEXT):
            if isinstance(text, str) and text.strip():
                return text
    return None


def _record(item, key, path, kind, seen):
    obj = item if isinstance(item, dict) else {}
    body = _extract_text(item, path, kind, extra=False)
    ids = _fields(obj, path, _IDS[kind])
    if key is not None:
        ids.insert(0, (path, key))
    if kind == "paragraph" and not ids and body is None:
        return None, None
    ident = _identifier(kind + "_id", path, ids)
    index_key = str(ident).strip()
    if index_key in seen:
        raise ValueError(f"duplicate {kind}_id {ident!r} at {path}, first at {seen[index_key]}")
    seen[index_key] = path
    return ident, body


def _extra_record(item, key, path):
    """Extract (ident_or_None, body_or_None) from an extra collection entry without raising on unlabelled items."""
    obj = item if isinstance(item, dict) else {}
    body = _extract_text(item, path, "paragraph", extra=True)
    ids = _fields(obj, path, _EXTRA_IDS)
    if key is not None:
        ids.insert(0, (path, key))
    if not ids:
        return None, body
    try:
        ident = _identifier("paragraph_id", path, ids)
    except ValueError:
        # Prefer the first valid explicit identifier if multiple alias keys exist (e.g. table_id + id).
        ident = None
        for _, val in ids:
            if (isinstance(val, str) and val.strip()) or type(val) is int:
                ident = val
                break
    return ident, body


def _questions(scopes, issues):
    sources = []
    for path, obj in scopes:
        sources.extend(_fields(obj, path, ("questions",)))
        task = obj.get("task")
        if isinstance(task, dict):
            sources.extend(_fields(task, path + ".task", ("questions",)))
    if len(sources) != 1:
        locations = ", ".join(path for path, _ in sources) or "none"
        raise ValueError(f"expected one questions collection, found {locations}")
    path, source = sources[0]
    seen, questions = {}, []
    for location, key, item in _entries(source, path, "question", extra=False):
        ident, body = _record(item, key, location, "question", seen)
        if body is None:
            issues.append(
                f"{location}: question_id={ident!r} requires input_error "
                "(missing, blank or unreadable question text)"
            )
            body = ""
        row = {"question_id": ident, "question": body}
        if isinstance(item, dict):
            row.update((k, item[k]) for k in _QUESTION_DETAILS if k in item)
        questions.append(row)
    if not questions:
        raise ValueError(f"{path}: empty questions collection")
    return questions


def _heading(obj, keys, fallback):
    for key in keys:
        label = obj.get(key)
        if isinstance(label, str) and label.strip():
            return label.strip()
    return fallback


def _groups(node, path, section, issues, case_scope=False):
    """Yield (is_extra, extra_kind, where, section, group) in document order."""
    for field, value in node.items():
        where = f"{path}.{field}"
        if field == "case" and path == "$" and isinstance(value, dict):
            yield from _groups(value, where, section, issues, case_scope=True)
        elif field == "paper" and case_scope:
            if isinstance(value, dict):
                yield from _groups(value, where, section, issues, case_scope=False)
            elif isinstance(value, list):
                yield False, None, where, section, value
            elif isinstance(value, str) and _LABEL.match(value.lstrip()):
                yield False, None, where, section, value
            else:
                issues.append(f"{where}: no inline numbered paper material")
        elif field == "paragraphs":
            yield False, None, where, section, value
        elif field in ("sections", "subsections"):
            if not value:
                issues.append(f"{where} ({section}): empty sections collection")
                continue
            if isinstance(value, dict) and any(k in value for k in _COLLECTIONS):
                children = [(where, section, value)]
            elif isinstance(value, list):
                children = [(f"{where}[{i}]", section, v) for i, v in enumerate(value)]
            elif isinstance(value, dict):
                children = [(f"{where}[{k!r}]", k, v) for k, v in value.items()]
            else:
                issues.append(f"{where}: unreadable sections collection")
                continue
            for location, inherited, child in children:
                if isinstance(child, dict):
                    heading = _heading(child, _HEADINGS, inherited)
                    if any(k in child for k in (*_COLLECTIONS, *_EXTRA_COLLECTIONS)):
                        yield from _groups(child, location, heading, issues, case_scope=False)
                    elif any(k in child for k in (*_IDS["paragraph"], *_TEXT["paragraph"])):
                        yield False, None, location, heading, child
                    elif (
                        child
                        and not any(k in child for k in (*_HEADINGS, *_POINTERS))
                        and all(isinstance(v, (str, dict)) for v in child.values())
                    ):
                        yield False, None, location, heading, child
                    else:
                        issues.append(f"{location} ({heading}): missing paragraph collection")
                elif isinstance(child, (list, str)):
                    yield False, None, location, inherited, child
                else:
                    issues.append(f"{location} ({inherited}): unreadable section")
        elif field in _EXTRA_COLLECTIONS:
            if value is None or value == "" or value == [] or value == {}:
                continue
            extra_label = _EXTRA_SECTION_LABELS[field]
            if not section:
                default_sec = extra_label
            elif extra_label.lower() in section.lower() or field.rstrip("s") in section.lower():
                default_sec = section
            else:
                default_sec = f"{section} - {extra_label}"
            # Support nested appendices/sections containing explicit paragraphs/sections.
            if isinstance(value, dict) and any(k in value for k in _COLLECTIONS):
                heading = _heading(value, _HEADINGS, default_sec)
                yield from _groups(value, where, heading, issues, case_scope=False)
            elif isinstance(value, list) and all(
                isinstance(el, dict) and any(k in el for k in _COLLECTIONS) for el in value
            ):
                for i, child in enumerate(value):
                    heading = _heading(child, _HEADINGS, default_sec)
                    yield from _groups(child, f"{where}[{i}]", heading, issues, case_scope=False)
            else:
                yield True, field, where, default_sec, value


def _paragraphs(root, issues):
    raw_groups = list(_groups(root, "$", "", issues, case_scope=True))
    primary_seen = {}
    primary_records = []
    primary_texts = {}  # stripped_text -> pid_str

    # Pass 1: primary paragraphs/sections (strict duplicate ID enforcement).
    for seq_idx, (is_extra, _, where, section, group) in enumerate(raw_groups):
        if is_extra:
            continue
        if not group:
            issues.append(f"{where} ({section}): empty paragraph collection")
            continue
        for sub_idx, (location, key, item) in enumerate(_entries(group, where, "paragraph", extra=False)):
            ident, body = _record(item, key, location, "paragraph", primary_seen)
            if ident is None and body is None:
                continue
            heading = section
            if isinstance(item, dict):
                heading = _heading(item, ("section", "section_title", "section_name"), section)
            if body is None:
                issues.append(
                    f"{location} ({heading}, paragraph_id={ident!r}): no readable paragraph text"
                )
            else:
                primary_texts[body.strip()] = str(ident).strip()
                primary_records.append(
                    (seq_idx, sub_idx, {"paragraph_id": ident, "section": heading, "text": body})
                )

    # Pass 2: extra collections (preserve real IDs, never duplicate primary, report unlabelled cleanly).
    extra_seen = {}
    extra_records = []
    unlabelled_extras = []
    for seq_idx, (is_extra, extra_kind, where, section, group) in enumerate(raw_groups):
        if not is_extra:
            continue
        for sub_idx, (location, key, item) in enumerate(_entries(group, where, "paragraph", extra=True)):
            if isinstance(item, dict) and any(k in item for k in _COLLECTIONS):
                # Mixed list inside an extra collection where one element has nested paragraphs.
                sub_groups = list(_groups(item, location, _heading(item, _HEADINGS, section), issues))
                for _, _, sub_w, sub_sec, sub_g in sub_groups:
                    for sub_loc, sub_key, sub_item in _entries(sub_g, sub_w, "paragraph", extra=True):
                        ident, body = _extra_record(sub_item, sub_key, sub_loc)
                        item_heading = _heading(sub_item, _HEADINGS, sub_sec) if isinstance(sub_item, dict) else sub_sec
                        _collect_extra_entry(
                            ident, body, sub_item, sub_loc, item_heading, extra_kind,
                            seq_idx, sub_idx, primary_seen, primary_texts, extra_seen,
                            extra_records, unlabelled_extras, issues,
                        )
                continue
            ident, body = _extra_record(item, key, location)
            heading = section
            if isinstance(item, dict):
                heading = _heading(item, _HEADINGS, section)
            _collect_extra_entry(
                ident, body, item, location, heading, extra_kind,
                seq_idx, sub_idx, primary_seen, primary_texts, extra_seen,
                extra_records, unlabelled_extras, issues,
            )

    merged = sorted(primary_records + extra_records, key=lambda r: (r[0], r[1]))
    paragraphs = [rec for _, _, rec in merged]
    if not paragraphs:
        issues.append("no readable numbered paragraphs available in the supplied case")
    return paragraphs, unlabelled_extras


def _collect_extra_entry(
    ident, body, item, location, heading, extra_kind,
    seq_idx, sub_idx, primary_seen, primary_texts, extra_seen,
    extra_records, unlabelled_extras, issues,
):
    if body is None:
        if ident is not None:
            issues.append(f"{location} ({heading}, paragraph_id={ident!r}): no readable {extra_kind} text")
        return
    stripped = body.strip()
    if ident is None:
        # Silently skip if this unlabelled text already appears verbatim in primary paragraphs.
        if stripped in primary_texts:
            return
        issues.append(
            f"{location} ({heading}): unlabelled {extra_kind} content without paragraph_id/id "
            "(omitted from citable paragraphs)"
        )
        unlabelled_extras.append({"location": location, "section": heading, "kind": extra_kind, "text": body})
        return
    index_key = str(ident).strip()
    if index_key in primary_seen:
        # Never duplicate a paragraph already present in paragraphs/sections.
        return
    if stripped in primary_texts:
        # Exact same text already collected under a primary paragraph.
        return
    if index_key in extra_seen:
        if extra_seen[index_key][1] != stripped:
            issues.append(
                f"{location}: duplicate {extra_kind} id {ident!r} conflicts with {extra_seen[index_key][0]}"
            )
        return
    extra_seen[index_key] = (location, stripped)
    extra_records.append(
        (seq_idx, sub_idx, {"paragraph_id": ident, "section": heading, "text": body})
    )


def _trim_span(text: str, s: int, e: int):
    while s < e and text[s].isspace():
        s += 1
    while e > s and text[e - 1].isspace():
        e -= 1
    return (s, e) if s < e else None


def _bounded_spans(text: str, start: int, end: int):
    """Split only ultra-long unpunctuated blocks (>600 chars) without overlap or number cuts."""
    trimmed = _trim_span(text, start, end)
    if trimmed is None:
        return
    s, e = trimmed
    if e - s <= _MAX_SPAN_CHARS:
        yield (s, e)
        return
    num_spans = [m.span() for m in _NUMBER_SPAN.finditer(text, s, e)]
    cur = s
    while e - cur > _MAX_SPAN_CHARS:
        limit = cur + _MAX_SPAN_CHARS
        # Prefer semicolon or whitespace break in the latter half that doesn't cut a number.
        cut = None
        for m in reversed(list(_SPACE_RE.finditer(text, cur + _MAX_SPAN_CHARS // 2, limit))):
            pos = m.start()
            if not any(ns < pos < ne for ns, ne in num_spans):
                cut = pos
                break
        if cut is None:
            cut = limit
            for ns, ne in num_spans:
                if ns < cut < ne:
                    cut = ne if ne <= e else ns
                    break
            if cut <= cur:
                cut = limit
        piece = _trim_span(text, cur, cut)
        if piece is not None:
            yield piece
        cur = cut
        while cur < e and text[cur].isspace():
            cur += 1
    tail = _trim_span(text, cur, e)
    if tail is not None:
        yield tail


def _prose_spans(text: str, start: int, end: int):
    """Split prose slice text[start:end] into exact verbatim sentence (s, e) spans."""
    cur = start
    for match in _SENTENCE_END.finditer(text, start, end):
        pos = match.end()
        tail_window = text[max(cur, pos - 24):pos]
        if _ABBREVIATION.search(tail_window):
            continue
        candidate = _trim_span(text, cur, pos)
        if candidate is None:
            cur = pos
            continue
        # Keep caption/label prefixes (e.g. "Table 2(a).", "Fig. 1.") attached to following sentence.
        if _CAPTION_PREFIX.match(text[candidate[0]:candidate[1]]):
            continue
        yield from _bounded_spans(text, cur, pos)
        cur = pos
    if cur < end:
        yield from _bounded_spans(text, cur, end)


def split_sentence_spans(body: str, section: str = "", pid: str = "") -> list[tuple[int, int]]:
    """Return strictly ordered, non-overlapping verbatim (start, end) spans for a paragraph."""
    is_refs = bool(_REF_SECTION.search(section or ""))
    is_multiline_table = ("\n" in body) and bool(
        _TABLE_SECTION.search(section or "") or _TABLE_PID.match(str(pid or ""))
    )
    is_row_mode = is_refs or is_multiline_table
    spans = []
    prose_start = 0
    offset = 0
    for line in body.splitlines(keepends=True):
        line_end = offset + len(line)
        stripped = line.strip()
        if not stripped or is_row_mode or _COLUMN.search(line) or _LIST_BULLET.match(line):
            if prose_start < offset:
                spans.extend(_prose_spans(body, prose_start, offset))
            if stripped:
                spans.extend(_bounded_spans(body, offset, line_end))
            prose_start = line_end
        offset = line_end
    if prose_start < len(body):
        spans.extend(_prose_spans(body, prose_start, len(body)))
    if not spans:
        whole = _trim_span(body, 0, len(body))
        if whole is not None:
            spans.append(whole)
    return spans


def slice_span(paragraph_text: str, spans: list[tuple[int, int]], start_idx: int, end_idx: int) -> str:
    """Slice exact verbatim substring covering 1-based sentence span [start_idx..end_idx]."""
    if not isinstance(start_idx, int) or not isinstance(end_idx, int):
        raise ValueError(f"sentence span indices must be integers, got ({start_idx!r}, {end_idx!r})")
    if start_idx < 1 or end_idx < start_idx or end_idx > len(spans):
        raise ValueError(
            f"sentence span {start_idx}-{end_idx} out of range (paragraph has {len(spans)} sentence(s))"
        )
    return paragraph_text[spans[start_idx - 1][0]:spans[end_idx - 1][1]]


def _extract_output_path(result: dict) -> str | None:
    contract = result.get("output_contract")
    if isinstance(contract, dict):
        for key in _OUTPUT_PATH_KEYS:
            val = contract.get(key)
            if isinstance(val, str) and val.strip().endswith(".json") and not val.strip().startswith("/input"):
                return val.strip()
        for val in contract.values():
            if isinstance(val, str):
                m = _OUTPUT_PATH_RE.search(val)
                if m:
                    return m.group(1)
    elif isinstance(contract, str):
        m = _OUTPUT_PATH_RE.search(contract)
        if m:
            return m.group(1)
    for key in _INSTRUCTIONS:
        val = result.get(key)
        if isinstance(val, str):
            m = _OUTPUT_PATH_RE.search(val)
            if m:
                return m.group(1)
        elif isinstance(val, dict):
            for sub_val in val.values():
                if isinstance(sub_val, str):
                    m = _OUTPUT_PATH_RE.search(sub_val)
                    if m:
                        return m.group(1)
    return None


def load_case(path) -> dict:
    """Load one Reading 04 case file with dual sentence locators and exact offsets.

    Raises ValueError on JSON/identity/schema faults and OSError on I/O errors.
    """
    raw = Path(path).read_bytes()
    root = json.loads(
        raw.decode("utf-8-sig"),
        object_pairs_hook=_unique_object,
        parse_constant=_invalid_constant,
    )
    if not isinstance(root, dict):
        raise ValueError("case JSON must be an object")

    cases = [("$", root)]
    if isinstance(root.get("case"), dict):
        cases.append(("$.case", root["case"]))
    papers = [
        (p + ".paper", obj["paper"])
        for p, obj in cases
        if isinstance(obj.get("paper"), dict)
    ]
    scopes = cases + papers

    result = _case_ids(cases, papers)
    result["source_key"] = hashlib.sha256(raw).hexdigest()[:16]

    for name in (*_INSTRUCTIONS, "output_contract"):
        fields = [(p, obj[name]) for p, obj in scopes if name in obj]
        if fields:
            first_path, value = fields[0]
            for p, other in fields[1:]:
                if other != value:
                    raise ValueError(f"conflicting {name} at {first_path}.{name} and {p}.{name}")
            result[name] = value
    if "task" not in result:
        result["task"] = next((result[k] for k in _INSTRUCTIONS if k in result), "")

    result["output_path"] = _extract_output_path(result)

    issues = []
    result["questions"] = _questions(scopes, issues)
    paragraphs, unlabelled_extras = _paragraphs(root, issues)

    refs = {}
    loc_refs = {}
    paragraph_map = {}
    paragraph_by_str = {}
    seq = 0

    for paragraph in paragraphs:
        pid = paragraph["paragraph_id"]
        pid_str = str(pid).strip()
        section = paragraph["section"]
        text = paragraph["text"]
        spans = split_sentence_spans(text, section, pid_str)
        sentences = []
        for idx, (s, e) in enumerate(spans, 1):
            seq += 1
            r_ref = f"R{seq}"
            loc = f"{pid_str}:{idx}"
            quote = text[s:e]
            entry = {
                "paragraph_id": pid,
                "section": section,
                "quote": quote,
                "loc": loc,
                "r_ref": r_ref,
                "index": idx,
                "start": s,
                "end": e,
            }
            refs[r_ref] = entry
            loc_refs[loc] = entry
            sentences.append(entry)
        paragraph["spans"] = spans
        paragraph["sentences"] = sentences
        paragraph_map[(type(pid), pid)] = paragraph
        paragraph_by_str[pid_str] = paragraph

    result.update(
        paragraphs=paragraphs,
        refs=refs,
        loc_refs=loc_refs,
        paragraph_map=paragraph_map,
        paragraph_by_str=paragraph_by_str,
        unlabelled_extras=unlabelled_extras,
        issues=issues,
    )
    return result


def _parse_salvaged_scalar(str_val, num_val, allow_float=False):
    if str_val is not None:
        try:
            return json.loads(f'"{str_val}"')
        except Exception:
            return str_val
    if num_val is not None:
        if allow_float and "." in num_val:
            try:
                val = float(num_val)
                return val if math.isfinite(val) else num_val
            except ValueError:
                return num_val
        try:
            return int(num_val)
        except ValueError:
            return num_val
    return None


def salvage_broken_case(path) -> dict:
    """Best-effort regex salvage for malformed/unreadable JSON files. Never raises."""
    error = ""
    text = ""
    try:
        raw = Path(path).read_bytes()
        text = raw.decode("utf-8-sig", errors="replace")
    except Exception as exc:
        error = f"{type(exc).__name__}: {exc}"

    def find_scalar(key, allow_float=False):
        num_pat = r"-?\d+(?:\.\d+)?" if allow_float else r"-?\d+"
        pat = rf'"{re.escape(key)}"\s*:\s*(?:"([^"\\]*(?:\\.[^"\\]*)*)"|({num_pat}))'
        m = re.search(pat, text)
        if not m:
            return None
        return _parse_salvaged_scalar(m.group(1), m.group(2), allow_float=allow_float)

    case_id = find_scalar("case_id")
    paper_id = find_scalar("paper_id")
    material_version = find_scalar("material_version", allow_float=True)

    qids = []
    seen_qids = set()
    for qkey in ("question_id", "qid"):
        pat = rf'"{qkey}"\s*:\s*(?:"([^"\\]*(?:\\.[^"\\]*)*)"|(-?\d+))'
        for m in re.finditer(pat, text):
            val = _parse_salvaged_scalar(m.group(1), m.group(2))
            if val is not None and (type(val), val) not in seen_qids:
                seen_qids.add((type(val), val))
                qids.append(val)
        if qids:
            break

    out_hint = None
    m_out = _OUTPUT_PATH_RE.search(text)
    if m_out:
        out_hint = m_out.group(1)

    return {
        "case_id": case_id if case_id is not None else "unknown_case",
        "paper_id": paper_id if paper_id is not None else "unknown_paper",
        "material_version": material_version if material_version is not None else "unknown",
        "question_ids": qids,
        "output_path": out_hint,
        "error": error,
    }
