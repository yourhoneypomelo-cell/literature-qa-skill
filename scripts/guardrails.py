#!/usr/bin/env python3
"""Zero-dependency Harbor runtime guardrails for literature-qa v4.2.0.

Provides:
  - Strict JSON I/O (rejects duplicate keys, NaN, Infinity) & atomic UTF-8 LF writers
  - Silent multi-format companion document text extraction (PDF/DOCX/XML/HTML/TeX)
  - Dynamic output_contract adaptation & JSON Schema validation (additionalProperties, enum)
  - Honest early checkpoint management with .checkpoint_sha anti-stale guard
  - Index-mapped lossless verbatim grounding (L1+L2 w/ superscript/LaTeX math normalization),
    multi-fragment '...' elided quote grounding (L4_elided), and >= 0.86 fuzzy source snapping
  - Low-false-positive bilingual (EN + ZH) numeric token extraction & comparison
  - Recursive placeholder scanner (exempts verbatim quotes)
  - Safe AST arithmetic & stdlib scientific stat engine (pct_change, kn_pct, ratio, diff, compare, f1, sum, mean, ci95, t2, chi2_2x2)
"""

from __future__ import annotations

import sys

sys.dont_write_bytecode = True

import ast
import contextlib
import difflib
import hashlib
import json
import math
import operator
import os
import pathlib
import re
import shutil
import subprocess
import unicodedata
import xml.etree.ElementTree as ET
import zipfile
from typing import Any

CONTRACT_META_KEYS = {
    "format", "output_file", "notes", "instructions", "description", "comment",
    "examples", "title", "$schema", "$id", "schema_version", "version",
}
SCHEMA_WRAPPERS = ("output_contract", "result_schema", "json_schema", "output_schema", "schema")

_WORDXML_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"

# Numeric token regex: handles thousand separators, decimals, scientific notation,
# sentence-ending integers ("batch size 8."), and multiplier/unit suffixes ("8x", "2.22x", "32k", "16-token")
# while still blocking embedded identifier digits (P28, A100, CO2, 1.2.3).
_NUM_RE = re.compile(
    r"(?<![A-Za-z0-9_.])[-−+]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?(?:[eE][-−+]?\d+)?(?![0-9_]|\.[0-9])"
)

# Structural references & non-measurement indices stripped from Chinese/English claim text
_STRUCT_REF_EN_RE = re.compile(
    r"\b(?:Fig(?:ure|s)?\.?|Table|Tab(?:le)?s?\.?|Tbl\.?|Section|Sec(?:tion)?s?\.?|"
    r"Eq(?:uation|s)?\.?|Ref(?:erence|s)?\.?|Appendix|App\.?|Panel|Scheme|Step|Phase|Case|Part|Run|Trial|"
    r"Paragraph|Para\.?|Line|Row|Col(?:umn)?|Page|Pages|pp?\.?|Vol\.?|No\.?|Ch(?:apter)?\.?|"
    r"Table\s*S|Fig\.?\s*S|S|P|Q|C)\s*[-#]?\s*\d+(?:[._-]\d+)*[A-Za-z]?\b",
    re.IGNORECASE,
)
_STRUCT_REF_ZH_RE = re.compile(
    r"(?:图|表|附表|附图|表注|图注|第|节|小节|章节|公式|方程|段落|段|文献|参考文献|附录|问题|子问|步骤|阶段|组|列|行|页|条|项|次|篇|个|类|种)\s*"
    r"(?:[A-Za-z]?\d+(?:[._-]\d+)*[A-Za-z]?)"
)
_STRUCT_ORDINAL_ZH_RE = re.compile(
    r"第\s*[一二两三四五六七八九十百零\d]+\s*(?:节|小节|章|部分|段|题|问|组|条|项|步|次|篇|页|行|列|表|图|个|种|类)"
)
# Chinese small-integer discourse counters (e.g. "3种状态", "2处冲突", "4个条件") — excludes measurement units
_ZH_DISCOURSE_COUNT_RE = re.compile(
    r"(?<![0-9.%％-])([1-9])\s*(?:种|类|项|个|组|处|条|篇|位|套|步|部分|方面|条件|状态|方案|变体|指标|模型|催化剂|段落)(?![0-9.%％])"
)
# Alloy / material code patterns like Ti-6Al-4V, Al-7075, Ni-20Cr
_ALLOY_CODE_RE = re.compile(r"\b[A-Z][a-z]?(?:-\d+(?:\.\d+)?[A-Z][a-z]?)+(?![0-9])")
_BRACKET_ENUM_RE = re.compile(r"(?:[\(（\[【]\s*\d{1,2}\s*[\)）\]】]|[①②③④⑤⑥⑦⑧⑨⑩])")
_YEAR_RE = re.compile(r"^(?:19|20)\d{2}$")

_EN_WORD_NUMS: dict[str, str] = {
    "zero": "0", "one": "1", "single": "1", "once": "1",
    "two": "2", "twice": "2", "double": "2", "both": "2", "pair": "2",
    "three": "3", "triple": "3", "four": "4", "five": "5",
    "six": "6", "seven": "7", "eight": "8", "nine": "9", "ten": "10",
    "eleven": "11", "twelve": "12", "dozen": "12", "thirteen": "13",
    "fourteen": "14", "fifteen": "15", "sixteen": "16", "seventeen": "17",
    "eighteen": "18", "nineteen": "19", "twenty": "20", "thirty": "30",
    "forty": "40", "fifty": "50", "sixty": "60", "seventy": "70",
    "eighty": "80", "ninety": "90", "hundred": "100", "thousand": "1000",
    "half": "0.5",
}
_ZH_WORD_NUMS: dict[str, str] = {
    "零": "0", "一": "1", "二": "2", "两": "2", "三": "3", "四": "4",
    "五": "5", "六": "6", "七": "7", "八": "8", "九": "9", "十": "10",
}
_ZH_DECREASE_RE = re.compile(
    r"(?:下降|降低|减少|减小|缩短|衰减|损失|降幅|减幅|低了|低于|减少约|下降约|降低约|降低了|下降了|减少了)\s*"
    r"([+]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?)\s*(%|％|倍|个百分点)?"
)


def configure_stdio() -> None:
    """Force UTF-8 stdout/stderr on Windows/C-locale Linux without crashing."""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass


def read_text_safe(path: pathlib.Path | str) -> str:
    data = pathlib.Path(path).read_bytes()
    for enc in ("utf-8-sig", "utf-8", "gb18030", "utf-16"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    return data.decode("latin-1", errors="replace")


def read_json_strict(path_or_text: str | pathlib.Path) -> Any:
    """Parse JSON strictly: reject duplicate object keys, NaN, and Infinity."""
    text = read_text_safe(path_or_text) if isinstance(path_or_text, pathlib.Path) else path_or_text

    def _no_dups(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        out: dict[str, Any] = {}
        for k, v in pairs:
            if k in out:
                raise ValueError(f"Duplicate JSON key: {k!r}")
            out[k] = v
        return out

    def _bad_const(val: str) -> Any:
        raise ValueError(f"Non-finite JSON constant: {val!r}")

    def _finite_float(val: str) -> float:
        num = float(val)
        if not math.isfinite(num):
            raise ValueError(f"Non-finite JSON float: {val!r}")
        return num

    return json.loads(
        text,
        object_pairs_hook=_no_dups,
        parse_constant=_bad_const,
        parse_float=_finite_float,
    )


def load_json_or_jsonl(path: pathlib.Path | str) -> Any:
    """Load strict JSON or fall back to JSONL array."""
    text = read_text_safe(path)
    try:
        return read_json_strict(text)
    except Exception:
        rows = []
        for line in text.splitlines():
            s = line.strip()
            if s:
                rows.append(read_json_strict(s))
        if not rows:
            raise ValueError(f"Empty JSON/JSONL file: {path}")
        return rows


def write_json_atomic(path: pathlib.Path | str, obj: Any, indent: int = 2) -> str:
    """Atomically write deterministic UTF-8 LF JSON (allow_nan=False) and return SHA-256."""
    p = pathlib.Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    raw = (json.dumps(obj, ensure_ascii=False, indent=indent, allow_nan=False) + "\n").encode("utf-8")
    tmp = p.with_name(p.name + ".tmp")
    tmp.write_bytes(raw)
    os.replace(tmp, p)
    return hashlib.sha256(raw).hexdigest()


def write_text_atomic(path: pathlib.Path | str, text: str) -> None:
    p = pathlib.Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    clean = text.replace("\r\n", "\n").replace("\r", "\n")
    if clean and not clean.endswith("\n"):
        clean += "\n"
    tmp = p.with_name(p.name + ".tmp")
    tmp.write_bytes(clean.encode("utf-8"))
    os.replace(tmp, p)


def sha256_file(path: pathlib.Path | str) -> str:
    h = hashlib.sha256()
    with pathlib.Path(path).open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def json_equal(a: Any, b: Any) -> bool:
    """Type-strict JSON equality (True != 1, False != 0)."""
    if type(a) is bool or type(b) is bool:
        return type(a) is type(b) and a == b
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return a == b
    if type(a) is not type(b):
        return False
    if isinstance(a, list):
        return len(a) == len(b) and all(json_equal(x, y) for x, y in zip(a, b))
    if isinstance(a, dict):
        return a.keys() == b.keys() and all(json_equal(a[k], b[k]) for k in a)
    return a == b


def extract_companion_text(path: pathlib.Path) -> tuple[str, str]:
    """Silently extract plain text from PDF, DOCX, XML, HTML, or TeX companion files."""
    ext = path.suffix.lower()
    if ext == ".pdf":
        try:
            with contextlib.redirect_stdout(sys.stderr):
                try:
                    import pymupdf as _pdf_mod  # type: ignore
                except ImportError:
                    import fitz as _pdf_mod  # type: ignore
            try:
                _pdf_mod.TOOLS.mupdf_display_errors(False)
            except Exception:
                pass
            doc = _pdf_mod.open(str(path))
            pages = []
            for idx, page in enumerate(doc, 1):
                txt = (page.get_text("text") or "").strip()
                if txt:
                    pages.append(f"[Page {idx}]\n{txt}")
            doc.close()
            if pages:
                return "\n\n".join(pages), ""
        except Exception:
            pass
        pdftotext = shutil.which("pdftotext")
        if pdftotext:
            try:
                proc = subprocess.run(
                    [pdftotext, "-layout", str(path), "-"],
                    capture_output=True, text=True, timeout=30,
                )
                if proc.returncode == 0 and proc.stdout.strip():
                    return proc.stdout, ""
            except Exception:
                pass
        return "", "pdf_extraction_unavailable_or_empty"
    if ext == ".docx":
        try:
            with zipfile.ZipFile(path, "r") as zf:
                if "word/document.xml" not in zf.namelist():
                    return "", "docx_missing_document_xml"
                root = ET.fromstring(zf.read("word/document.xml"))
                paras = []
                for pel in root.iter(f"{{{_WORDXML_NS}}}p"):
                    line = "".join(t.text or "" for t in pel.iter(f"{{{_WORDXML_NS}}}t")).strip()
                    if line:
                        paras.append(line)
                return "\n\n".join(paras), ""
        except Exception as exc:
            return "", f"docx_error:{type(exc).__name__}"
    if ext in {".xml", ".html", ".htm"}:
        try:
            raw = read_text_safe(path)
            cleaned = re.sub(r"<script[\s\S]*?</script>|<style[\s\S]*?</style>", " ", raw, flags=re.I)
            cleaned = re.sub(r"</(?:p|div|li|tr|h[1-6]|sec|title|abstract|caption|td|th)>", "\n\n", cleaned, flags=re.I)
            cleaned = re.sub(r"<[^>]+>", " ", cleaned)
            cleaned = re.sub(r"[ \t]+", " ", cleaned)
            return cleaned.strip(), ""
        except Exception as exc:
            return "", f"markup_error:{type(exc).__name__}"
    if ext == ".tex":
        try:
            raw = read_text_safe(path)
            cleaned = re.sub(r"(?m)(?<!\\)%.*$", "", raw)
            return cleaned.strip(), ""
        except Exception as exc:
            return "", f"tex_error:{type(exc).__name__}"
    return "", f"unsupported_ext:{ext}"


# ------------------------------------------------------------------ checkpoint
def write_early_checkpoint(result_path: pathlib.Path, work_dir: pathlib.Path, payload: dict[str, Any]) -> bool:
    """Write a non-overwriting early skeleton checkpoint and track its SHA."""
    if result_path.exists():
        return False
    work_dir.mkdir(parents=True, exist_ok=True)
    digest = write_json_atomic(result_path, payload)
    write_text_atomic(work_dir / ".checkpoint_sha", digest)
    return True


def clear_checkpoint_marker(work_dir: pathlib.Path) -> None:
    marker = work_dir / ".checkpoint_sha"
    if marker.exists():
        try:
            marker.unlink()
        except OSError:
            pass


# ------------------------------------------------------------------ output_contract
def extract_contract_schema(case_obj: dict[str, Any] | None) -> dict[str, Any]:
    if not isinstance(case_obj, dict):
        return {}
    cur: Any = case_obj
    for key in SCHEMA_WRAPPERS:
        if isinstance(cur, dict) and isinstance(cur.get(key), dict):
            cur = cur[key]
    return cur if isinstance(cur, dict) and cur is not case_obj else {}


def parse_status_enum(contract: dict[str, Any]) -> list[str]:
    if not isinstance(contract, dict):
        return []
    props = contract.get("properties")
    if isinstance(props, dict) and isinstance(props.get("status"), dict):
        enum_vals = props["status"].get("enum")
        if isinstance(enum_vals, list) and all(isinstance(x, str) for x in enum_vals):
            return list(enum_vals)
    raw_st = contract.get("status")
    if isinstance(raw_st, str):
        m = re.search(r"([a-z][a-z0-9_]*(?:\|[a-z][a-z0-9_]*)+)", raw_st.strip())
        if m:
            return m.group(1).split("|")
    return []


def map_status_to_enum(desired: str, allowed: list[str]) -> str:
    if not allowed or desired in allowed:
        return desired
    synonyms = {
        "answered": ["answered", "completed", "complete", "success", "ok", "done", "verified"],
        "partial": ["partial", "partially_completed", "incomplete", "needs_review"],
        "insufficient_evidence": ["insufficient_evidence", "unable_to_judge", "undeterminable", "unverifiable", "partial"],
        "input_error": ["input_error", "failed", "error", "blocked", "invalid_input", "partial"],
    }
    for cand in synonyms.get(desired, [desired]):
        if cand in allowed:
            return cand
    return allowed[0]


def adapt_result_to_contract(payload: dict[str, Any], case_obj: dict[str, Any] | None) -> dict[str, Any]:
    """Adapt result payload to declared output_contract (enum, extra keys, additionalProperties=false)."""
    out = dict(payload)
    if not isinstance(case_obj, dict):
        return out
    if "case_id" in case_obj:
        out["case_id"] = case_obj["case_id"]
    contract = extract_contract_schema(case_obj)
    if not contract:
        return out
    allowed_st = parse_status_enum(contract)
    if allowed_st and "status" in out and isinstance(out["status"], str):
        out["status"] = map_status_to_enum(out["status"], allowed_st)

    props = contract.get("properties") if isinstance(contract.get("properties"), dict) else None
    if props:
        for k, sub in props.items():
            if k not in out:
                t = sub.get("type") if isinstance(sub, dict) else None
                t0 = t[0] if isinstance(t, list) and t else t
                kl = k.lower()
                if "uncert" in kl or "gap" in kl:
                    out[k] = out.get("uncertainties", [])
                elif "claim" in kl or "evidence" in kl:
                    out[k] = out.get("claims", [])
                elif "cover" in kl or "scope" in kl:
                    out[k] = out.get("coverage", {})
                elif "answer" in kl or "response" in kl:
                    out[k] = out.get("answers", [])
                else:
                    out[k] = [] if t0 == "array" else ({} if t0 == "object" else ("" if t0 == "string" else None))
        if contract.get("additionalProperties") is False:
            allowed_keys = set(props.keys()) | ({"case_id"} if "case_id" in case_obj else set())
            extras = {k: out.pop(k) for k in list(out.keys()) if k not in allowed_keys}
            if extras and "result" in out and isinstance(out["result"], dict):
                r_sub = props.get("result")
                if not (isinstance(r_sub, dict) and r_sub.get("additionalProperties") is False):
                    out["result"].setdefault("_extended_metadata", extras)
    else:
        for k in contract:
            if k in CONTRACT_META_KEYS or k in out:
                continue
            kl = k.lower()
            if "uncert" in kl or "gap" in kl or "limit" in kl:
                out[k] = out.get("uncertainties", [])
            elif "claim" in kl or "evidence" in kl:
                out[k] = out.get("claims", [])
            elif "cover" in kl or "scope" in kl:
                out[k] = out.get("coverage", {})
            elif "answer" in kl or "response" in kl:
                out[k] = out.get("answers", [])
            elif kl in ("summary", "explanation", "report", "note"):
                out[k] = out.get("executive_summary", "")
            elif kl == "sources":
                out[k] = [{"paper_id": out.get("paper_id"), "material_version": out.get("material_version")}]
            elif kl in ("artifacts", "files", "outputs"):
                out[k] = out.get("artifacts", [])
            else:
                out[k] = [] if k.endswith("s") else {}
    return out


def _check_json_type(val: Any, expected: str | list[str]) -> bool:
    types = [expected] if isinstance(expected, str) else list(expected)
    for t in types:
        if t == "null" and val is None:
            return True
        if t == "boolean" and type(val) is bool:
            return True
        if t == "integer" and type(val) is int:
            return True
        if t == "number" and type(val) in (int, float):
            return True
        if t == "string" and isinstance(val, str):
            return True
        if t == "array" and isinstance(val, list):
            return True
        if t == "object" and isinstance(val, dict):
            return True
    return False


def _validate_node(val: Any, schema: dict[str, Any], path: str, errors: list[str]) -> None:
    if not isinstance(schema, dict):
        return
    if val is None and schema.get("nullable") is True:
        return
    if "type" in schema and not _check_json_type(val, schema["type"]):
        errors.append(f"{path}: expected type {schema['type']!r}, got {type(val).__name__}")
        return
    if "const" in schema and not json_equal(val, schema["const"]):
        errors.append(f"{path}: value {val!r} != const {schema['const']!r}")
    if "enum" in schema and not any(json_equal(val, opt) for opt in schema["enum"]):
        errors.append(f"{path}: value {val!r} not in enum {schema['enum']!r}")
    if isinstance(val, dict):
        props = schema.get("properties") if isinstance(schema.get("properties"), dict) else {}
        for req in schema.get("required", []):
            if req not in val:
                errors.append(f"{path}: missing required key {req!r}")
        if schema.get("additionalProperties") is False and props:
            extras = sorted(k for k in val if k not in props and k != "case_id")
            if extras:
                errors.append(f"{path}: additionalProperties=false forbids keys {extras}")
        for k, sub in props.items():
            if k in val and isinstance(sub, dict):
                _validate_node(val[k], sub, f"{path}.{k}", errors)
    if isinstance(val, list) and isinstance(schema.get("items"), dict):
        for i, elem in enumerate(val):
            _validate_node(elem, schema["items"], f"{path}[{i}]", errors)


def validate_contract_file(
    result_path: pathlib.Path,
    case_obj: dict[str, Any] | None = None,
    work_dir: pathlib.Path | None = None,
) -> list[str]:
    errors: list[str] = []
    if not result_path.is_file():
        return [f"missing result file: {result_path}"]
    try:
        res = read_json_strict(result_path)
    except Exception as exc:
        return [f"strict JSON parse failed: {exc}"]
    if not isinstance(res, dict):
        return ["result.json root must be a JSON object"]
    if work_dir and (work_dir / ".checkpoint_sha").is_file():
        ckpt = (work_dir / ".checkpoint_sha").read_text(encoding="utf-8").strip()
        if ckpt and sha256_file(result_path) == ckpt:
            errors.append("result.json still equals unreplaced early checkpoint")
    if isinstance(case_obj, dict):
        if "case_id" in case_obj and not json_equal(res.get("case_id"), case_obj["case_id"]):
            errors.append(f"case_id mismatch: expected {case_obj['case_id']!r}, got {res.get('case_id')!r}")
        contract = extract_contract_schema(case_obj)
        if contract:
            if isinstance(contract.get("properties"), dict):
                for prop in contract["properties"]:
                    if prop not in res:
                        errors.append(f"missing contract field {prop!r}")
                _validate_node(res, contract, "$", errors)
            else:
                for k in contract:
                    if k not in CONTRACT_META_KEYS and k not in res:
                        errors.append(f"missing contract field {k!r}")
                allowed = parse_status_enum(contract)
                if allowed and "status" in res and res["status"] not in allowed:
                    errors.append(f"status {res['status']!r} not in contract enum {allowed!r}")
    return errors


# ------------------------------------------------------------------ normalization & numbers
_LATEX_MATH_SUBS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\\pm\b"), "±"),
    (re.compile(r"\\times\b"), "×"),
    (re.compile(r"\\mu\b"), "μ"),
    (re.compile(r"\\(?:degree|circ)\b|\^\\?circ\b"), "°"),
    (re.compile(r"\\leq?\b"), "<="),
    (re.compile(r"\\geq?\b"), ">="),
    (re.compile(r"(?<=[A-Za-z0-9)\]])\^\{\s*([-−+]?\d+)\s*\}"), r"\1"),
    (re.compile(r"(?<=[A-Za-z0-9)\]])\^([-−+]?\d+)"), r"\1"),
)


def _normalize_math_ascii(text: str) -> str:
    """Normalize ASCII/LaTeX unit exponents & symbols (e.g. cm^2 -> cm2 matching NFKC cm²)."""
    s = str(text or "")
    for pat, repl in _LATEX_MATH_SUBS:
        s = pat.sub(repl, s)
    return s


def normalize_text(text: str, *, lower: bool = False) -> str:
    s = _normalize_math_ascii(text)
    s = unicodedata.normalize("NFKC", s)
    s = (
        s.replace("\u2018", "'").replace("\u2019", "'").replace("\u2032", "'")
        .replace("\u201c", '"').replace("\u201d", '"')
        .replace("\u00a0", " ").replace("\u00b5", "\u03bc")
    )
    s = re.sub(r"[\u2010\u2011\u2012\u2013\u2014\u2015\u2212]", "-", s)
    s = re.sub(r"([A-Za-z])-\s*\n\s*([A-Za-z])", r"\1\2", s)
    s = re.sub(r"\s+", " ", s).strip()
    return s.lower() if lower else s


def _normalize_source_with_map(source_text: str) -> tuple[str, list[tuple[int, int]]]:
    """Normalize source_text to lowercase while tracking exact original (start, end) spans per char.

    Guarantees that any match in the normalized string slices back to an exact contiguous
    substring of the original source_text (e.g. matching '0.08 cm^2' returns '0.08 cm²').
    """
    src = str(source_text or "")
    out_chars: list[str] = []
    spans: list[tuple[int, int]] = []
    in_ws = True  # trim leading whitespace
    i = 0
    n = len(src)
    while i < n:
        ch = src[i]
        # Collapse hyphenated linebreaks between ASCII letters
        if ch == "-" and i > 0 and src[i - 1].isalpha():
            j = i + 1
            saw_nl = False
            while j < n and src[j] in " \t\r\n":
                if src[j] == "\n":
                    saw_nl = True
                j += 1
            if saw_nl and j < n and src[j].isalpha():
                i = j
                continue
        if ch.isspace() or ch == "\u00a0":
            if not in_ws:
                out_chars.append(" ")
                spans.append((i, i + 1))
                in_ws = True
            i += 1
            continue
        in_ws = False
        # Skip ASCII caret right before exponent digits after letter/digit (matches cm^2 in source too)
        if ch == "^" and i > 0 and (src[i - 1].isalnum() or src[i - 1] in ")]") and i + 1 < n and (
            src[i + 1].isdigit() or (src[i + 1] in "-+−{" and i + 2 < n)
        ):
            i += 1
            continue
        piece = unicodedata.normalize("NFKC", ch)
        piece = (
            piece.replace("\u2018", "'").replace("\u2019", "'").replace("\u2032", "'")
            .replace("\u201c", '"').replace("\u201d", '"')
            .replace("\u00a0", " ").replace("\u00b5", "\u03bc")
        )
        piece = re.sub(r"[\u2010\u2011\u2012\u2013\u2014\u2015\u2212]", "-", piece)
        piece = piece.lower()
        for pc in piece:
            if pc.isspace():
                if not in_ws:
                    out_chars.append(" ")
                    spans.append((i, i + 1))
                    in_ws = True
            else:
                in_ws = False
                out_chars.append(pc)
                spans.append((i, i + 1))
        i += 1
    while out_chars and out_chars[-1] == " ":
        out_chars.pop()
        spans.pop()
    return "".join(out_chars), spans


def canonical_num(tok: str) -> str:
    t = unicodedata.normalize("NFKC", str(tok or "")).replace("\u2212", "-").replace(",", "").lstrip("+")
    try:
        v = float(t)
        if not math.isfinite(v):
            return t
        if v == 0:
            return "0"
        return "%.6g" % v
    except ValueError:
        return t


def numeric_variants(tok: str) -> set[str]:
    raw = unicodedata.normalize("NFKC", str(tok or "")).replace("\u2212", "-").replace(",", "").lstrip("+")
    out = {raw, canonical_num(raw)}
    try:
        v = float(raw)
        if math.isfinite(v):
            if v.is_integer():
                out.add(str(int(v)))
            out.add(f"{v:g}")
            if v < 0:
                out.add(canonical_num(str(abs(v))))
    except ValueError:
        pass
    return {x for x in out if x}


def extract_raw_numbers(text: str) -> list[str]:
    """Extract raw numeric tokens from source text (splitting numeric ranges)."""
    cleaned = unicodedata.normalize("NFKC", str(text or "")).replace("\u2212", "-")
    cleaned = re.sub(r"\\[,;:! ]", " ", cleaned)
    cleaned = re.sub(r"(?<=\d)\s*[\u2013\u2014-]\s*(?=\d)", " ", cleaned)
    return [m.group(0).replace(",", "").lstrip("+") for m in _NUM_RE.finditer(cleaned)]


def source_number_bank(text: str) -> set[str]:
    """Build normalized numeric vocabulary for a source paragraph/quote."""
    bank: set[str] = set()
    for tok in extract_raw_numbers(text):
        bank.update(numeric_variants(tok))
        if tok.startswith("-"):
            bank.update(numeric_variants(tok[1:]))
    for w in re.findall(r"[A-Za-z]+", str(text or "")):
        wl = w.lower()
        if wl in _EN_WORD_NUMS:
            bank.update(numeric_variants(_EN_WORD_NUMS[wl]))
    for ch, d in _ZH_WORD_NUMS.items():
        if ch in str(text or ""):
            bank.update(numeric_variants(d))
    return bank


def extract_claim_numbers_zero_fp(claim_text: str) -> list[str]:
    """Extract measurement numbers from a Chinese/English claim, masking structural indices & years."""
    s = unicodedata.normalize("NFKC", str(claim_text or "")).replace("\u2212", "-")
    # Strip structural references in EN & ZH (e.g., Table 2, Fig. 3a, P12, 第3.2节, 表2, 图1)
    s = _STRUCT_ORDINAL_ZH_RE.sub(" ", s)
    s = _STRUCT_REF_EN_RE.sub(" ", s)
    s = _STRUCT_REF_ZH_RE.sub(" ", s)
    s = _ZH_DISCOURSE_COUNT_RE.sub(" ", s)
    s = _BRACKET_ENUM_RE.sub(" ", s)
    # Strip alloy codes (Ti-6Al-4V) and chemical/model subscript digits (CO2, H2O, g-C3N4, INT8, FP16)
    s = _ALLOY_CODE_RE.sub(" ", s)
    s = re.sub(r"(?<=[A-Za-z])\d+(?=[A-Za-z\s,.;:)\]）】，。；：/]|$)", " ", s)
    # Strip trailing period before punctuation
    s = re.sub(r"\.(?=\s|$|[，。；：、,;:\)])", " ", s)
    nums: list[str] = []
    seen: set[str] = set()
    for tok in extract_raw_numbers(s):
        if _YEAR_RE.match(tok.lstrip("-")):
            continue
        cn = canonical_num(tok)
        if cn not in seen:
            seen.add(cn)
            nums.append(tok)
    return nums


def claim_number_matches_bank(tok: str, claim_text: str, bank: set[str]) -> bool:
    """Check if a claim numeric token is grounded in source bank (handles Chinese decrease phrasing)."""
    cands = numeric_variants(tok)
    if cands & bank:
        return True
    # Chinese decrease phrasing ("下降 22.2%" matches "-22.2%" or "22.2%")
    for m in _ZH_DECREASE_RE.finditer(claim_text or ""):
        val = m.group(1)
        if numeric_variants(val) & cands:
            if (numeric_variants("-" + val) | numeric_variants(val)) & bank:
                return True
    # Single-digit count tolerance if matched via absolute value
    if tok.lstrip("-") in {"0", "1", "2", "3", "4", "5", "6", "7", "8", "9"} and (numeric_variants(tok.lstrip("-")) & bank):
        return True
    return False


# ------------------------------------------------------------------ 5-level quote grounding
def find_with_numeric_boundary(needle: str, haystack: str) -> int:
    """Locate needle in haystack rejecting partial-number slices (e.g. '50 uL' inside '150 uL')."""
    if not needle or not haystack:
        return -1
    idx = haystack.find(needle)
    while idx != -1:
        before = haystack[idx - 1] if idx > 0 else " "
        after_pos = idx + len(needle)
        after = haystack[after_pos] if after_pos < len(haystack) else " "
        after2 = haystack[after_pos + 1] if after_pos + 1 < len(haystack) else " "
        before2 = haystack[idx - 2] if idx >= 2 else " "
        bad_left = needle[0].isdigit() and (before.isdigit() or (before == "." and before2.isdigit()))
        bad_right = needle[-1].isdigit() and (after.isdigit() or (after == "." and after2.isdigit()))
        if not bad_left and not bad_right:
            return idx
        idx = haystack.find(needle, idx + 1)
    return -1


def _fuzzy_span_snap(quote: str, source_text: str, min_ratio: float = 0.86) -> str | None:
    """Snap a near-verbatim quote (>= 0.86 similarity) to exact source text, preserving all numeric tokens."""
    raw = normalize_text(source_text, lower=False)
    tn = raw.lower()
    qn = normalize_text(quote, lower=True)
    if not qn or len(qn) < 12 or len(tn) != len(raw):
        return None
    sm = difflib.SequenceMatcher(None, tn, qn, autojunk=False)
    m = sm.find_longest_match(0, len(tn), 0, len(qn))
    if m.size < 8:
        return None
    approx_start = max(0, m.a - m.b)
    best = (0.0, 0, 0)
    lo = max(0, approx_start - 16)
    hi = min(len(tn), approx_start + 17)
    min_len = max(8, len(qn) - 10)
    max_len = min(len(tn), len(qn) + 11)
    for st in range(lo, hi):
        for length in range(min_len, max_len, 2):
            en = min(len(tn), st + length)
            cand_sm = difflib.SequenceMatcher(None, tn[st:en], qn, autojunk=False)
            if cand_sm.real_quick_ratio() < max(min_ratio, best[0]):
                continue
            if cand_sm.quick_ratio() < max(min_ratio, best[0]):
                continue
            ratio = cand_sm.ratio()
            if ratio > best[0]:
                best = (ratio, st, en)
    if best[0] < min_ratio:
        return None
    st, en = best[1], min(len(raw), best[2])
    while st > 0 and (raw[st - 1].isalnum() or (raw[st - 1] == "." and st >= 2 and raw[st - 2].isdigit())):
        st -= 1
    while en < len(raw) and (raw[en].isalnum() or (raw[en] == "." and en + 1 < len(raw) and raw[en + 1].isdigit())):
        en += 1
    frag = raw[st:en].strip(" ,;")
    if not frag:
        return None
    # Guard: snapped span must satisfy numeric-boundary verbatim re-check in normalized source
    if find_with_numeric_boundary(frag.lower(), tn) == -1:
        return None
    # Guard: snapped span must preserve the exact ordered numeric sequence (prevents digit mutation & prev-row bleed)
    q_seq = [canonical_num(n).lstrip("-") for n in extract_raw_numbers(_normalize_math_ascii(quote))]
    f_seq = [canonical_num(n).lstrip("-") for n in extract_raw_numbers(_normalize_math_ascii(frag))]
    if q_seq != f_seq:
        return None
    return frag


def ground_quote_fast_verbatim(quote: str, source_text: str) -> dict[str, Any]:
    """Fast O(len) lossless verbatim grounding (L1_exact + index-mapped L2_norm)."""
    q = str(quote or "").strip().strip('"“”')
    q = re.sub(r"^\.\.\.|\.\.\.$|^…|…$", "", q).strip()
    if not q or not source_text:
        return {"matched": False, "verified": "NOT_FOUND", "level": None, "quote": q}

    # L1: exact substring with numeric boundary guard
    idx = find_with_numeric_boundary(q, source_text)
    if idx != -1:
        return {
            "matched": True,
            "verified": "verbatim",
            "level": "L1_exact",
            "quote": source_text[idx : idx + len(q)],
        }

    # L2: index-mapped normalized Unicode / dash / superscript / whitespace match -> exact original slice
    s_norm_low, spans = _normalize_source_with_map(source_text)
    q_norm_low = normalize_text(q, lower=True)
    if q_norm_low and spans:
        idx2 = find_with_numeric_boundary(q_norm_low, s_norm_low)
        if idx2 != -1 and idx2 + len(q_norm_low) - 1 < len(spans):
            orig_st = spans[idx2][0]
            orig_en = spans[idx2 + len(q_norm_low) - 1][1]
            snapped = source_text[orig_st:orig_en]
            return {
                "matched": True,
                "verified": "verbatim",
                "level": "L2_norm",
                "quote": snapped,
            }

    return {"matched": False, "verified": "NOT_FOUND", "level": None, "quote": q}


def ground_quote_in_paragraph(quote: str, source_text: str) -> dict[str, Any]:
    """5-level lossless quote grounding within one paragraph.

    Returns dict(matched, verified, level, quote):
      - L1_exact: exact substring w/ numeric boundary guard -> verified='verbatim'
      - L2_norm: index-mapped NFKC/dash/superscript/whitespace match -> verified='verbatim' (exact source slice)
      - L3_jats: JATS spacing match (returns exact source sentence) -> verified='repaired_to_source'
      - L4_elided: ALL >=8-char segments around '...' match verbatim in order -> verified='verbatim'
      - L4_ellipsis: longest >=10-char segment around '...' -> verified='repaired_to_source'
      - L5_fuzzy: SequenceMatcher >= 0.86 word-boundary snap -> verified='repaired_to_source'
    """
    fast = ground_quote_fast_verbatim(quote, source_text)
    if fast["matched"]:
        return fast
    q = fast["quote"]
    if not q or not source_text:
        return fast

    # L3: JATS spacing-normalized match (preserves adjacent number separation)
    def _compact(s: str) -> str:
        x = normalize_text(s, lower=True)
        x = re.sub(r"(?<=\d)\s+(?=\d)", "|", x)
        return re.sub(r"\s+", "", x)

    qc = _compact(q)
    sc = _compact(source_text)
    if len(qc) >= 6 and find_with_numeric_boundary(qc, sc) != -1:
        for sent in re.split(r"(?<=[.!?。！？\n])\s*", source_text):
            st = sent.strip()
            if st and find_with_numeric_boundary(qc, _compact(st)) != -1:
                return {
                    "matched": True,
                    "verified": "repaired_to_source",
                    "level": "L3_jats",
                    "quote": st,
                }
        return {
            "matched": True,
            "verified": "repaired_to_source",
            "level": "L3_jats",
            "quote": normalize_text(q, lower=False),
        }

    # L4: multi-fragment ordered elided quote (all >=8-char fragments verbatim in order), else longest anchor
    if "..." in q or "\u2026" in q:
        segs_all = [seg.strip() for seg in re.split(r"\.\.\.|\u2026", q) if len(seg.strip()) >= 8]
        if len(segs_all) >= 2:
            cursor = 0
            snapped_parts: list[str] = []
            all_ok = True
            for seg in segs_all:
                sub = ground_quote_fast_verbatim(seg, source_text[cursor:])
                if not sub["matched"]:
                    all_ok = False
                    break
                pos = source_text.find(sub["quote"], cursor)
                if pos == -1:
                    all_ok = False
                    break
                snapped_parts.append(sub["quote"])
                cursor = pos + len(sub["quote"])
            if all_ok and len(snapped_parts) == len(segs_all):
                return {
                    "matched": True,
                    "verified": "verbatim",
                    "level": "L4_elided",
                    "quote": " ... ".join(snapped_parts),
                    "segments": snapped_parts,
                }
        segs = [seg.strip() for seg in re.split(r"\.\.\.|\u2026", q) if len(seg.strip()) >= 10]
        for seg in sorted(segs, key=len, reverse=True):
            sub = ground_quote_in_paragraph(seg, source_text)
            if sub["matched"]:
                return {
                    "matched": True,
                    "verified": "repaired_to_source",
                    "level": "L4_ellipsis",
                    "quote": sub["quote"],
                }

    # L5: high-precision fuzzy snap (>= 0.86) preserving numeric tokens
    snapped_fuzzy = _fuzzy_span_snap(q, source_text, min_ratio=0.86)
    if snapped_fuzzy:
        return {
            "matched": True,
            "verified": "repaired_to_source",
            "level": "L5_fuzzy",
            "quote": snapped_fuzzy,
        }

    return {"matched": False, "verified": "NOT_FOUND", "level": None, "quote": q}


# ------------------------------------------------------------------ placeholder scanner
_PLACEHOLDER_RE = re.compile(
    r"(?:\b(?:TODO|TBD|FIXME|XXX|PLACEHOLDER)\b|\[(?:insert|fill|todo|tbd)[^\]]{0,40}\]|"
    r"<(?:insert|fill|todo|tbd)[^>]{0,40}>|待补充|待填写|占位符)",
    re.IGNORECASE,
)


def scan_placeholders(obj: Any, *, exempt_keys: set[str] | None = None, path: str = "$") -> list[str]:
    """Recursively scan output JSON for leftover placeholders, exempting verbatim quote strings."""
    ex = exempt_keys if exempt_keys is not None else {"quote", "searched", "question"}
    hits: list[str] = []
    if isinstance(obj, dict):
        for k, v in obj.items():
            if k in ex:
                continue
            hits.extend(scan_placeholders(v, exempt_keys=ex, path=f"{path}.{k}"))
    elif isinstance(obj, list):
        for i, elem in enumerate(obj):
            hits.extend(scan_placeholders(elem, exempt_keys=ex, path=f"{path}[{i}]"))
    elif isinstance(obj, str):
        m = _PLACEHOLDER_RE.search(obj)
        if m:
            hits.append(f"{path}: placeholder {m.group(0)!r}")
    return hits


# ------------------------------------------------------------------ safe arithmetic & stdlib stats
_BIN_OPS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
}
_UNARY_OPS = {ast.UAdd: operator.pos, ast.USub: operator.neg}
_SAFE_FUNCS: dict[str, Any] = {
    "abs": abs,
    "round": round,
    "min": min,
    "max": max,
    "sqrt": math.sqrt,
    "log": math.log,
    "log10": math.log10,
    "exp": lambda x: math.exp(x) if -500 <= x <= 500 else (_ for _ in ()).throw(ValueError("exp out of range")),
    "pow": lambda a, b: math.pow(a, b) if abs(b) <= 100 else (_ for _ in ()).throw(ValueError("pow out of range")),
}


def safe_eval_expr(expr: str) -> float:
    """Safely evaluate basic arithmetic & bounded math functions via AST whitelist (no eval/DoS)."""
    tree = ast.parse(expr.strip(), mode="eval")

    def _ev(node: ast.AST) -> float:
        if isinstance(node, ast.Expression):
            return _ev(node.body)
        if isinstance(node, ast.Constant) and type(node.value) in (int, float):
            return float(node.value)
        if isinstance(node, ast.UnaryOp) and type(node.op) in _UNARY_OPS:
            return _UNARY_OPS[type(node.op)](_ev(node.operand))
        if isinstance(node, ast.BinOp) and type(node.op) in _BIN_OPS:
            return _BIN_OPS[type(node.op)](_ev(node.left), _ev(node.right))
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in _SAFE_FUNCS and not node.keywords:
            args = [_ev(a) for a in node.args]
            return float(_SAFE_FUNCS[node.func.id](*args))
        raise ValueError(f"Disallowed AST node: {type(node).__name__}")

    val = _ev(tree)
    if not math.isfinite(val):
        raise ValueError("Non-finite arithmetic result")
    return val


def _betacf(a: float, b: float, x: float) -> float:
    """Continued fraction for regularized incomplete beta (Numerical Recipes, stdlib only)."""
    qab, qap, qam = a + b, a + 1.0, a - 1.0
    c = 1.0
    d = 1.0 - qab * x / qap
    if abs(d) < 1e-30:
        d = 1e-30
    d = 1.0 / d
    h = d
    for m in range(1, 200):
        m2 = 2 * m
        aa = m * (b - m) * x / ((qam + m2) * (a + m2))
        d = 1.0 + aa * d
        if abs(d) < 1e-30:
            d = 1e-30
        c = 1.0 + aa / c
        if abs(c) < 1e-30:
            c = 1e-30
        d = 1.0 / d
        h *= d * c
        aa = -(a + m) * (qab + m) * x / ((a + m2) * (qap + m2))
        d = 1.0 + aa * d
        if abs(d) < 1e-30:
            d = 1e-30
        c = 1.0 + aa / c
        if abs(c) < 1e-30:
            c = 1e-30
        d = 1.0 / d
        delta = d * c
        h *= delta
        if abs(delta - 1.0) < 1e-10:
            break
    return h


def betai(a: float, b: float, x: float) -> float:
    if x <= 0.0:
        return 0.0
    if x >= 1.0:
        return 1.0
    bt = math.exp(math.lgamma(a + b) - math.lgamma(a) - math.lgamma(b) + a * math.log(x) + b * math.log(1.0 - x))
    if x < (a + 1.0) / (a + b + 2.0):
        return bt * _betacf(a, b, x) / a
    return 1.0 - bt * _betacf(b, a, 1.0 - x) / b


def two_sided_t_p(t_val: float, df: float) -> float:
    if df <= 0:
        return float("nan")
    x = df / (df + t_val * t_val)
    return max(0.0, min(1.0, betai(0.5 * df, 0.5, x)))


def two_sided_z_p(z_val: float) -> float:
    return max(0.0, min(1.0, math.erfc(abs(z_val) / math.sqrt(2.0))))


def run_scientific_calc(op: str, nums: list[float], *, lower_is_better: bool = False) -> dict[str, Any]:
    """Deterministic stdlib scientific calculations returning value + formula + directional details."""
    o = op.strip().lower()
    if o in ("pct_change", "pct"):
        if len(nums) != 2 or nums[0] == 0:
            raise ValueError("pct_change requires 2 numbers: old new (old != 0)")
        val = (nums[1] - nums[0]) / nums[0] * 100.0
        rel = "increase (new > base)" if nums[1] > nums[0] else ("decrease (new < base)" if nums[1] < nums[0] else "equal")
        return {
            "value": round(val, 6),
            "unit": "%",
            "formula": f"({nums[1]} - {nums[0]}) / {nums[0]} * 100",
            "direction": f"base={nums[0]:g} -> new={nums[1]:g}: {rel}",
        }
    if o == "kn_pct":
        if len(nums) != 2 or nums[1] == 0:
            raise ValueError("kn_pct requires 2 numbers: k n (n != 0)")
        val = nums[0] / nums[1] * 100.0
        return {"value": round(val, 6), "unit": "%", "formula": f"{nums[0]} / {nums[1]} * 100"}
    if o == "ratio":
        if len(nums) != 2 or nums[1] == 0:
            raise ValueError("ratio requires 2 numbers: a b (b != 0)")
        val = nums[0] / nums[1]
        cmp_s = f"{nums[0]:g} > {nums[1]:g}" if nums[0] > nums[1] else (f"{nums[0]:g} < {nums[1]:g}" if nums[0] < nums[1] else "equal")
        return {"value": round(val, 6), "unit": "x", "formula": f"{nums[0]} / {nums[1]}", "direction": cmp_s}
    if o == "diff":
        if len(nums) != 2:
            raise ValueError("diff requires 2 numbers: a b")
        val = nums[0] - nums[1]
        cmp_s = f"{nums[0]:g} > {nums[1]:g}" if nums[0] > nums[1] else (f"{nums[0]:g} < {nums[1]:g}" if nums[0] < nums[1] else "equal")
        return {"value": round(val, 6), "unit": "", "formula": f"{nums[0]} - {nums[1]}", "direction": cmp_s}
    if o == "compare":
        if len(nums) != 2:
            raise ValueError("compare requires 2 numbers: a b")
        a, b = nums
        diff_v = round(a - b, 6)
        ratio_v = round(a / b, 6) if b != 0 else None
        pct_v = round((a - b) / b * 100.0, 4) if b != 0 else None
        if a > b:
            rel = f"{a:g} > {b:g}"
            win = "second (lower=better)" if lower_is_better else "first (higher=better)"
        elif a < b:
            rel = f"{a:g} < {b:g}"
            win = "first (lower=better)" if lower_is_better else "second (higher=better)"
        else:
            rel = f"{a:g} == {b:g}"
            win = "tie"
        out: dict[str, Any] = {
            "value": diff_v,
            "unit": "",
            "diff": diff_v,
            "formula": f"compare({a:g} vs {b:g})",
            "direction": f"{rel}; better={win}",
        }
        if ratio_v is not None:
            out["ratio"] = ratio_v
        if pct_v is not None:
            out["pct_vs_second"] = pct_v
        return out
    if o == "f1":
        if len(nums) != 2 or (nums[0] + nums[1]) == 0:
            raise ValueError("f1 requires 2 numbers: precision recall")
        val = 2.0 * nums[0] * nums[1] / (nums[0] + nums[1])
        return {"value": round(val, 6), "unit": "", "formula": f"2*{nums[0]}*{nums[1]}/({nums[0]}+{nums[1]})"}
    if o == "sum":
        if not nums:
            raise ValueError("sum requires >= 1 number")
        return {"value": round(sum(nums), 6), "unit": "", "formula": " + ".join(f"{x:g}" for x in nums)}
    if o == "mean":
        if not nums:
            raise ValueError("mean requires >= 1 number")
        return {"value": round(sum(nums) / len(nums), 6), "unit": "", "formula": f"mean({len(nums)} values)"}
    if o == "ci95":
        if len(nums) != 3 or nums[2] <= 1:
            raise ValueError("ci95 requires 3 numbers: mean sd n (n > 1)")
        m, sd, n = nums
        se = sd / math.sqrt(n)
        lo, hi = m - 1.96 * se, m + 1.96 * se
        return {"value": round(m, 6), "se": round(se, 6), "ci95": [round(lo, 6), round(hi, 6)], "formula": f"{m} ± 1.96*{sd}/sqrt({n:g})"}
    if o == "t2":
        if len(nums) != 6 or nums[2] <= 1 or nums[5] <= 1:
            raise ValueError("t2 requires 6 numbers: m1 sd1 n1 m2 sd2 n2")
        m1, s1, n1, m2, s2, n2 = nums
        v1, v2 = (s1 * s1) / n1, (s2 * s2) / n2
        se = math.sqrt(v1 + v2)
        if se == 0:
            raise ValueError("zero standard error in t2")
        t_val = (m1 - m2) / se
        df = ((v1 + v2) ** 2) / ((v1 * v1) / (n1 - 1.0) + (v2 * v2) / (n2 - 1.0))
        p_val = two_sided_t_p(t_val, df)
        return {"value": round(t_val, 6), "df": round(df, 4), "p": round(p_val, 6), "diff": round(m1 - m2, 6), "formula": f"Welch t({m1}±{s1}[n={n1:g}] vs {m2}±{s2}[n={n2:g}])"}
    if o == "chi2_2x2":
        if len(nums) != 4 or any(x < 0 for x in nums):
            raise ValueError("chi2_2x2 requires 4 non-negative counts: a b c d")
        a, b, c, d = nums
        tot = a + b + c + d
        denom = (a + b) * (c + d) * (a + c) * (b + d)
        if tot == 0 or denom == 0:
            raise ValueError("degenerate 2x2 table")
        chi2 = tot * ((a * d - b * c) ** 2) / denom
        p_val = two_sided_z_p(math.sqrt(chi2))
        or_val = round((a * d) / (b * c), 6) if (b * c) > 0 else None
        return {"value": round(chi2, 6), "p": round(p_val, 6), "odds_ratio": or_val, "formula": f"chi2_2x2({a:g},{b:g},{c:g},{d:g})"}
    raise ValueError(f"Unknown calc op {op!r}; supported: pct_change, kn_pct, ratio, diff, compare, f1, sum, mean, ci95, t2, chi2_2x2")
