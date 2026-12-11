"""Deterministic zero-dependency Reading 04 Literature QA engine (v2.2.0).

Pure Python 3.12 standard library. Five subcommands:
  inspect  - single-shot dossier (metadata, subparts, cross-lingual BM25 map,
             scientific watchlist, full/targeted verbatim indexed paper, draft skeleton)
  read     - on-demand targeted reading by section, paragraph_id, or --find terms
  build    - materialize draft -> formal Reading-04 JSON with strict verification,
             atomic write + readback, and 6 surgical soft scientific advisories
  check    - strict formal validation + scientific advisories on existing result.json
  fallback - fail-safe input_error result.json generator for corrupt/unreadable inputs
"""

import argparse
from bisect import bisect_left
from collections import Counter
from decimal import Decimal, InvalidOperation, localcontext
from functools import lru_cache
import json
import math
import os
from pathlib import Path
import re
import sys
import tempfile
import time

sys.dont_write_bytecode = True
for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        try:
            _stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass

_SCRIPT_DIR = str(Path(__file__).resolve().parent)
if _SCRIPT_DIR not in sys.path:
    sys.path.insert(0, _SCRIPT_DIR)

from caseio import load_case, salvage_broken_case, slice_span


IDENTITY = ("case_id", "paper_id", "material_version")
STATES = ("answered", "partial", "insufficient_evidence", "input_error")
KINDS = ("reported", "inferred")
MARKER = re.compile(r"\{\{([a-zA-Z][a-zA-Z0-9_]{0,31})\}\}")
NUMBER_RE = re.compile(
    r"(?<![A-Za-z0-9_.])[+\-−]?(?:(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?|\.\d+)(?:[eE][+\-−]?\d+)?"
)
SCI_NOT_RE = re.compile(
    r"(?<![A-Za-z0-9_.])([+\-−]?\d+(?:\.\d+)?)\s*[×xX*]\s*10\s*\^?\s*\{?([+\-−]?\d+)\}?"
)
SPAN_REF_RE = re.compile(r"^(.+):(\d+)-(\d+)$")
SINGLE_LOC_RE = re.compile(r"^(.+):(\d+)$")

STATUS_ALIASES = {
    "complete": "answered",
    "full": "answered",
    "fully_answered": "answered",
    "resolved": "answered",
    "ok": "answered",
    "partially_answered": "partial",
    "incomplete": "partial",
    "partial_answer": "partial",
    "partly_answered": "partial",
    "unanswerable": "insufficient_evidence",
    "not_reported": "insufficient_evidence",
    "missing_evidence": "insufficient_evidence",
    "insufficient": "insufficient_evidence",
    "cannot_answer": "insufficient_evidence",
    "no_evidence": "insufficient_evidence",
    "not_mentioned": "insufficient_evidence",
    "error": "input_error",
    "read_error": "input_error",
    "parse_error": "input_error",
    "invalid_input": "input_error",
}

KIND_ALIASES = {
    "measured": "reported",
    "observed": "reported",
    "fact": "reported",
    "direct": "reported",
    "author_explanation": "reported",
    "stated": "reported",
    "explicit": "reported",
    "original": "reported",
    "verbatim": "reported",
    "experimental": "reported",
    "paper_reported": "reported",
    "derived": "inferred",
    "calculated": "inferred",
    "deduced": "inferred",
    "conclusion": "inferred",
    "estimated": "inferred",
    "computed": "inferred",
    "inference": "inferred",
    "synthesis": "inferred",
    "synthesized": "inferred",
    "extrapolated": "inferred",
}

# Bilingual Chinese -> English STEM concept dictionary for cross-lingual BM25.
ZH_EN_LEXICON: dict[str, tuple[str, ...]] = {
    # Materials & Mechanical Engineering
    "拉伸": ("tensile", "stretch", "elongation", "uts"),
    "抗拉": ("tensile", "uts", "ultimate"),
    "屈服": ("yield", "ys", "plastic"),
    "强度": ("strength", "mpa", "gpa"),
    "韧性": ("toughness", "ductility", "impact"),
    "延展": ("elongation", "ductility", "ductile"),
    "硬度": ("hardness", "hv", "hrc", "vickers"),
    "疲劳": ("fatigue", "cycle", "cyclic", "s-n"),
    "磨损": ("wear", "friction", "tribolog", "abrasion"),
    "粗糙度": ("roughness", "ra", "rz", "surface"),
    "孔隙": ("porosity", "pore", "void", "defect"),
    "致密": ("density", "densif", "relative density"),
    "热处理": ("heat treatment", "thermal", "post-treatment"),
    "退火": ("anneal", "annealing", "annealed"),
    "淬火": ("quench", "quenching", "quenched"),
    "时效": ("aging", "ageing", "aged"),
    "烧结": ("sinter", "sintering", "sintered"),
    "涂层": ("coating", "coated", "layer", "film"),
    "表面": ("surface", "interface", "topography"),
    "扫描": ("scan", "scanning", "sem", "ebsd", "laser"),
    "微米": ("micrometre", "micrometer", "µm", "um"),
    "纳米": ("nanometre", "nanometer", "nm"),
    "晶粒": ("grain", "crystallite", "hall-petch"),
    "晶界": ("grain boundary", "boundary"),
    "相变": ("phase", "transformation", "martensite", "austenite"),
    "显微组织": ("microstructure", "microstructural", "morphology"),
    "微观结构": ("microstructure", "microstructural", "morphology"),
    "腐蚀": ("corrosion", "corrosive", "electrochemical", "pitting"),
    "断裂": ("fracture", "crack", "brittle", "ductile"),
    "裂纹": ("crack", "cracking", "propagation"),
    "残余应力": ("residual stress", "stress", "compressive", "tensile"),
    "应力": ("stress", "mpa"),
    "应变": ("strain", "deformation"),
    "模量": ("modulus", "young", "elastic"),
    "增材": ("additive", "lpbf", "slm", "ded", "printing"),
    "打印": ("printing", "printed", "additive", "build"),
    "功率": ("power", "watt", "laser"),
    "速度": ("speed", "velocity", "rate"),
    "合金": ("alloy", "ti", "al", "steel", "ni"),
    "陶瓷": ("ceramic", "alumina", "oxide"),
    "氧化铝": ("alumina", "al2o3", "ceramic"),
    "支承面": ("land", "lands", "support", "carrier"),
    "定位座": ("nest", "locating", "fixture"),
    "载体": ("carrier", "carriers"),
    "台阶": ("step", "height", "datum"),
    "标尺": ("scale", "count", "counts", "conversion"),
    "印刷": ("printed", "transcribed", "table"),
    "计数": ("count", "counts", "flagged", "number"),
    "分表": ("panel", "table"),
    "批次": ("lot", "batch", "shift"),
    "筛选": ("screen", "screening", "screened", "qualify", "qualified"),
    "逐件": ("individual", "carrier", "packing"),
    "装箱": ("packing", "qualified", "ledger"),
    "发运": ("dispatch", "qualified", "at least"),
    "就位": ("seating", "first-minute", "minute"),
    "首分钟": ("first-minute", "panel", "seating"),
    "右支承": ("right", "land"),
    "左支承": ("left", "land"),
    "双面": ("both", "lands", "flagged"),
    "两侧": ("both", "lands", "flagged"),
    "交叉": ("both", "overlap", "flagged", "omits"),
    # CS & Machine Learning
    "准确率": ("accuracy", "acc", "correct"),
    "精度": ("precision", "accuracy", "fp16", "bf16", "int8", "int4"),
    "召回": ("recall", "retrieval", "hit"),
    "延迟": ("latency", "delay", "time", "ms", "ttft"),
    "时延": ("latency", "delay", "ms"),
    "吞吐": ("throughput", "tokens/s", "qps", "tps"),
    "显存": ("memory", "vram", "gpu", "gb", "hbm"),
    "内存": ("memory", "ram", "gb", "footprint"),
    "参数": ("parameter", "parameters", "param", "weight", "billion"),
    "量化": ("quantization", "quantized", "int4", "int8", "fp8", "bit"),
    "稀疏": ("sparse", "sparsity", "pruning", "prune"),
    "剪枝": ("pruning", "prune", "pruned", "sparsity"),
    "注意力": ("attention", "kv", "cache", "head", "self-attention"),
    "消融": ("ablation", "ablate", "without", "component"),
    "过拟合": ("overfit", "overfitting", "generalization"),
    "基线": ("baseline", "baselines", "vanilla", "standard"),
    "微调": ("fine-tune", "finetune", "fine-tuning", "lora", "sft", "adapter"),
    "困惑度": ("perplexity", "ppl"),
    "收敛": ("converge", "convergence", "converged"),
    "训练": ("train", "training", "epoch", "step", "pretrain"),
    "推理": ("inference", "decode", "decoding", "prefill", "serving"),
    "基准": ("benchmark", "reference", "baseline", "eval"),
    "数据集": ("dataset", "corpus", "split", "test", "benchmark"),
    "梯度": ("gradient", "backprop", "optimizer"),
    "损失": ("loss", "objective", "cross-entropy"),
    "模型": ("model", "architecture", "transformer", "llm", "network"),
    "蒸馏": ("distill", "distillation", "student", "teacher"),
    "采样": ("sampling", "sample", "temperature"),
    "路由": ("routing", "router", "moe", "expert"),
    "上下文": ("context", "window", "length", "long-context"),
    "检索": ("retrieval", "retrieve", "rag", "search"),
    "压缩": ("compression", "compress", "kv", "cache"),
    "加速": ("speedup", "acceleration", "faster", "latency"),
    "复杂度": ("complexity", "flops", "overhead"),
    "鲁棒": ("robust", "robustness", "perturbation"),
    "幻觉": ("hallucination", "factual", "faithful"),
    "校准": ("calibration", "calibrate", "calibrated", "bench", "ece"),
    # Environmental Engineering & Photocatalysis
    "光催化": ("photocataly", "catalyst", "photocatalyst", "photocatalytic"),
    "降解": ("degradation", "degrade", "removal", "remove", "efficiency"),
    "吸附": ("adsorption", "adsorb", "adsorbed", "equilibrium"),
    "暗吸附": ("dark", "adsorption", "equilibrium"),
    "矿化": ("mineralization", "mineralize", "toc", "cod", "co2"),
    "自由基": ("radical", "radicals", "hydroxyl", "superoxide", "oh", "o2"),
    "空穴": ("hole", "holes", "h+"),
    "电子": ("electron", "electrons", "e-", "charge"),
    "载流子": ("carrier", "charge", "recombination", "separation"),
    "捕集剂": ("scavenger", "trapping", "quench", "edta", "ipa", "bq", "tba"),
    "淬灭": ("quench", "quenching", "scavenger", "trapping"),
    "异质结": ("heterojunction", "z-scheme", "s-scheme", "type-ii", "junction"),
    "带隙": ("bandgap", "band gap", "ev", "vb", "cb", "valence", "conduction"),
    "可见光": ("visible", "light", "vis", "xenon", "led"),
    "紫外": ("uv", "ultraviolet", "light"),
    "波长": ("wavelength", "nm", "spectrum", "absorption"),
    "光照": ("irradiation", "illumination", "light", "lamp"),
    "投加量": ("dosage", "dose", "loading", "catalyst"),
    "浓度": ("concentration", "initial", "mg/l", "ppm", "mmol"),
    "循环": ("cycle", "cycles", "recycle", "reusability", "reuse"),
    "稳定性": ("stability", "stable", "durability", "cycles"),
    "动力学": ("kinetic", "kinetics", "pseudo-first", "rate"),
    "速率常数": ("rate constant", "kinetic", "min-1"),
    "浸出": ("leach", "leaching", "metal", "ion", "icp"),
    "毒性": ("toxicity", "toxic", "ecotox", "intermediate"),
    "废水": ("wastewater", "effluent", "real water", "water"),
    "污染物": ("pollutant", "contaminant", "dye", "antibiotic", "phenol"),
    "阴离子": ("anion", "anions", "ion", "cl-", "hco3", "so4", "humic"),
    "比表面积": ("bet", "surface area", "m2/g"),
    "产氢": ("hydrogen", "h2", "evolution"),
    "还原": ("reduction", "reduce", "co2", "cr(vi)"),
    "氧化": ("oxidation", "oxidize", "reactive"),
    # Universal experimental, statistical & instrumentation terms
    "方法": ("method", "protocol", "procedure", "setup", "design"),
    "设计": ("design", "experimental", "study"),
    "分组": ("group", "cohort", "arm", "lot", "batch"),
    "对照": ("control", "reference", "baseline", "comparison", "shift"),
    "参照": ("reference", "baseline", "control"),
    "样本": ("sample", "specimen", "carrier", "carriers"),
    "样品": ("sample", "specimen"),
    "重复": ("replicate", "repeat", "repeating", "trial", "run"),
    "温度": ("temperature", "temp", "°c", "kelvin"),
    "时间": ("time", "duration", "transit", "min", "hour", "ns", "ms"),
    "时长": ("duration", "time", "min", "hour"),
    "压力": ("pressure", "mpa", "kpa", "bar", "pa"),
    "单位": ("unit", "units", "scale", "conversion"),
    "误差": ("error", "uncertainty", "deviation", "sd"),
    "标准差": ("standard deviation", "sd", "std", "error"),
    "显著": ("significant", "significance", "p-value"),
    "因果": ("causal", "causality", "attribute", "confound", "randomized"),
    "归因": ("attribute", "causal", "confound", "lot", "shift", "fixed"),
    "相关": ("correlation", "correlate", "associated"),
    "局限": ("limitation", "limitations", "caveat", "drawback", "omits"),
    "不足": ("limitation", "insufficient", "lack", "omits"),
    "未测": ("not measured", "unmeasured", "no independent", "did not measure"),
    "未报告": ("not reported", "unreported", "omits", "missing"),
    "缺失": ("missing", "omits", "omitted", "unavailable", "no independent"),
    "冲突": ("conflict", "discrepancy", "inconsistent", "contradict", "differ"),
    "矛盾": ("contradict", "inconsistent", "discrepancy", "conflict"),
    "勘误": ("correction", "erratum", "errata", "transcribed", "revised", "scale"),
    "更正": ("correction", "corrected", "revised", "erratum"),
    "表注": ("note", "notes", "footnote", "panel", "printed"),
    "图注": ("caption", "figure", "legend"),
    "机制": ("mechanism", "pathway", "explain", "reason"),
    "机理": ("mechanism", "pathway"),
    "解释": ("explain", "explanation", "suggest", "reason"),
    "推测": ("speculate", "suggest", "hypothesis", "may", "might"),
    "推断": ("infer", "derive", "deduce", "conclusion"),
    "换算": ("conversion", "convert", "scale", "micrometres"),
    "折合": ("conversion", "scale", "micrometres", "count"),
    "降幅": ("reduction", "relative", "decrease", "drop", "magnitude"),
    "幅值": ("magnitude", "step", "absolute"),
    "有符号": ("signed", "sign", "signs", "minus"),
    "带符号": ("signed", "sign", "signs"),
    "成本": ("cost", "economic", "price"),
    "能耗": ("energy", "power", "consumption"),
    "效率": ("efficiency", "yield", "rate"),
    "偏置": ("offset", "bias", "socket", "additive"),
    "时差": ("skew", "arrival", "launch", "timing", "transit"),
    "正反接": ("forward", "reverse", "wiring", "traded", "sockets"),
    "换接": ("reverse", "switched", "relay", "wiring", "traded"),
    "计数器": ("counter", "interval", "socket", "recorded", "relocked"),
    "线端": ("tip", "tips", "lead", "leads", "arrival"),
    "输出口": ("connector", "connectors", "bare", "launch", "output"),
    "串联": ("end to end", "series", "combined", "transit", "adapter"),
    "跳变": ("transient", "change", "trigger", "last"),
    "触发": ("trigger", "triggers", "pair"),
    "一发": ("one trigger", "single", "trigger"),
    "临界": ("threshold", "at least", "at most", "required", "minimum", "maximum"),
    "最窄": ("narrowest", "range", "minimum", "maximum", "bound"),
    "范围": ("range", "window", "bound", "minimum", "maximum"),
    "补查": ("omits", "independent", "probe", "additional", "missing", "check"),
    "独立测量": ("independent", "probe", "bench", "timed"),
    "折算": ("convert", "transit", "launch", "arrival", "skew"),
}

_EN_STOPWORDS = frozenset({
    "the", "a", "an", "of", "in", "on", "to", "for", "and", "or", "with", "by", "at",
    "from", "as", "is", "are", "was", "were", "be", "been", "being", "that", "this",
    "these", "those", "it", "its", "their", "they", "them", "we", "our", "us", "which",
    "who", "whom", "whose", "where", "when", "while", "if", "then", "than", "so", "but",
    "not", "no", "nor", "only", "just", "also", "all", "each", "every", "both", "either",
    "neither", "one", "two", "three", "per", "after", "before", "during", "between",
    "into", "onto", "over", "under", "across", "through", "about", "against", "within",
    "without", "more", "most", "less", "least", "such", "same", "other", "another",
    "any", "some", "can", "could", "may", "might", "must", "shall", "should", "will",
    "would", "had", "has", "have", "did", "do", "does", "used", "using", "use", "shown",
    "show", "shows", "given", "gives", "give", "value", "values", "mean", "total",
    "respectively", "here", "there", "however", "thus", "therefore", "furthermore",
})


# ---------------------------------------------------------------------------
# A. Core JSON, Numeric Boundary, Verbatim Matching & Atomic Write
# ---------------------------------------------------------------------------

def json_text(obj) -> str:
    return json.dumps(obj, ensure_ascii=False, allow_nan=False, separators=(",", ":"))


def read_json(path: Path):
    def unique(pairs):
        obj = {}
        for key, value in pairs:
            if key in obj:
                raise ValueError(f"{path}: duplicated JSON key {key!r}")
            obj[key] = value
        return obj

    def invalid_constant(name):
        raise ValueError(f"{path}: invalid JSON number {name}")

    return json.loads(
        path.read_text(encoding="utf-8-sig"),
        object_pairs_hook=unique,
        parse_constant=invalid_constant,
    )


def nonblank(value, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field} needs nonempty text")
    return value


def as_list(value, field: str) -> list:
    if not isinstance(value, list):
        raise ValueError(f"{field} needs a list")
    return value


@lru_cache(maxsize=256)
def numeric_spans(source: str) -> tuple[tuple[int, int], ...]:
    return tuple(m.span() for m in NUMBER_RE.finditer(source))


def cuts_number(spans: tuple[tuple[int, int], ...], position: int) -> bool:
    idx = bisect_left(spans, (position,)) - 1
    return idx >= 0 and position < spans[idx][1]


def _typography_pattern(quote: str) -> str:
    """Build a regex allowing only visual typography/whitespace equivalences."""
    q = quote.strip()
    parts = []
    i = 0
    n = len(q)
    while i < n:
        ch = q[i]
        if ch.isspace():
            while i < n and q[i].isspace():
                i += 1
            parts.append(r"\s+")
            continue
        if ch == "℃":
            parts.append(r"(?:℃|°\s*C)")
            i += 1
            continue
        if ch == "°":
            j = i + 1
            while j < n and q[j].isspace():
                j += 1
            if j < n and q[j] == "C":
                parts.append(r"(?:℃|°\s*C)")
                i = j + 1
                continue
        if ch in ("\u00b5", "\u03bc"):
            parts.append(r"[\u00b5\u03bc]")
        elif ch in ("-", "\u2212", "\u2013", "\u2014", "\u2010"):
            parts.append(r"[-\u2212\u2013\u2014\u2010]")
        elif ch in ("'", "\u2018", "\u2019"):
            parts.append(r"['\u2018\u2019]")
        elif ch in ('"', "\u201c", "\u201d"):
            parts.append(r'["\u201c\u201d]')
        else:
            parts.append(re.escape(ch))
        i += 1
    return "".join(parts)


def _match_pattern_checked(source: str, pattern: str) -> str | None:
    spans = numeric_spans(source)
    first = None
    saw_cut = False
    for hit in re.finditer(pattern, source):
        if cuts_number(spans, hit.start()) or cuts_number(spans, hit.end()):
            saw_cut = True
            continue
        if first is None:
            first = hit.group()
    if first is not None:
        return first
    if saw_cut:
        raise ValueError("quote cuts through a source number; include its full value and context")
    return None


def verbatim_match(source: str, quote: str, flexible: bool) -> str:
    """Verify quote occurs verbatim in source without cutting numbers.

    In flexible (draft) mode, recovers exact verbatim substring from source across
    benign whitespace or Unicode typography differences (e.g. µ/μ, −/-, curly quotes).
    In strict (check) mode, requires exact byte-for-byte substring match.
    """
    if quote == source:
        return quote
    if quote in source:
        matched = _match_pattern_checked(source, re.escape(quote))
        if matched is not None:
            return matched
    if not flexible:
        raise ValueError("quote does not occur in the specified paragraph")

    tokens = quote.split()
    if tokens:
        ws_pattern = r"\s+".join(re.escape(tok) for tok in tokens)
        matched = _match_pattern_checked(source, ws_pattern)
        if matched is not None:
            return matched

    typo_pattern = _typography_pattern(quote)
    if typo_pattern:
        matched = _match_pattern_checked(source, typo_pattern)
        if matched is not None:
            return matched

    raise ValueError("quote does not occur in the specified paragraph")


def atomic_write_json(path: Path, data: dict, verify_fn=None) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = None
    try:
        with tempfile.NamedTemporaryFile(
            "w", encoding="utf-8", newline="\n", dir=path.parent, suffix=".tmp", delete=False
        ) as f:
            temp = Path(f.name)
            json.dump(data, f, ensure_ascii=False, allow_nan=False, indent=2)
            f.write("\n")
        parsed = read_json(temp)
        if verify_fn is not None:
            verify_fn(parsed)
        os.replace(temp, path)
        temp = None
    finally:
        if temp is not None:
            temp.unlink(missing_ok=True)


# ---------------------------------------------------------------------------
# B. State & Wall-Clock Management
# ---------------------------------------------------------------------------

def default_tmp_path(filename: str) -> Path:
    if os.name == "nt":
        return Path(tempfile.gettempdir()) / filename
    return Path("/tmp") / filename


def load_state(state_path: Path | None, source_key: str, budget_sec: int) -> dict:
    now = time.time()
    fresh = {
        "source_key": source_key,
        "t0": now,
        "budget_sec": budget_sec,
        "read_sections": [],
        "read_paragraphs": [],
        "table_note_links": {},
        "watchlist_conflicts": [],
        "inspect_mode": "",
    }
    if state_path is None or not state_path.is_file():
        return fresh
    try:
        data = json.loads(state_path.read_text(encoding="utf-8-sig"))
    except Exception:
        return fresh
    if not isinstance(data, dict) or data.get("source_key") != source_key:
        return fresh
    for k, default_val in fresh.items():
        if k not in data:
            data[k] = default_val
    if budget_sec:
        data["budget_sec"] = budget_sec
    return data


def save_state(state_path: Path | None, state: dict) -> None:
    if state_path is None:
        return
    try:
        atomic_write_json(state_path, state)
    except OSError:
        pass


def _summarize_section_coverage(case: dict, read_pids: set[str]) -> tuple[list[str], list[dict]]:
    """Compute truthful read_sections and unread_sections from exact read paragraph IDs."""
    sec_to_pids: dict[str, list[str]] = {}
    for p in case["paragraphs"]:
        sec = p["section"]
        if sec:
            sec_to_pids.setdefault(sec, []).append(str(p["paragraph_id"]))
    read_secs: list[str] = []
    unread_secs: list[dict] = []
    for sec, pids in sec_to_pids.items():
        read_in = [pid for pid in pids if pid in read_pids]
        unread_in = [pid for pid in pids if pid not in read_pids]
        if read_in and not unread_in:
            read_secs.append(sec)
        elif read_in and unread_in:
            r_preview = ",".join(read_in[:6]) + (f",...(+{len(read_in) - 6})" if len(read_in) > 6 else "")
            u_preview = ",".join(unread_in[:6]) + (f",...(+{len(unread_in) - 6})" if len(unread_in) > 6 else "")
            read_secs.append(f"{sec} ({r_preview})")
            unread_secs.append({"section": f"{sec} ({u_preview})", "reason": "not yet read"})
        else:
            unread_secs.append({"section": sec, "reason": "not yet read"})
    return read_secs, unread_secs


def merge_read_tracking(state: dict, case: dict, printed_pids: list[str]) -> None:
    seen_pids = set(state.get("read_paragraphs", []))
    seen_pids.update(printed_pids)
    ordered_pids = [str(p["paragraph_id"]) for p in case["paragraphs"] if str(p["paragraph_id"]) in seen_pids]
    state["read_paragraphs"] = ordered_pids

    # Recompute read_sections truthfully from exact read paragraphs:
    # full section name only when all paragraphs of that section were read;
    # otherwise record the exact partial paragraph range.
    read_secs, _ = _summarize_section_coverage(case, seen_pids)
    state["read_sections"] = read_secs


def format_clock(state: dict, extra: str = "") -> str:
    budget = max(1, int(state.get("budget_sec", 900)))
    elapsed = max(0.0, time.time() - float(state.get("t0", time.time())))
    remaining = max(0.0, budget - elapsed)
    base = f"[CLOCK] elapsed={elapsed:.1f}s/{budget}s remaining={remaining:.1f}s"
    return f"{base} | {extra}" if extra else base


# ---------------------------------------------------------------------------
# C. Sub-Question Decomposition
# ---------------------------------------------------------------------------

_ASK_CUE_RE = re.compile(
    r"[？?]|什么|多少|哪|是否|能否|可否|如何|怎样|怎么|为何|为什么|几|"
    r"请(?!求)|给出|列出|说明|指出|解释|比较|计算|列式|判断|复核|分析|评估|结合|若|分别|哪些|哪个|究竟"
)
_EXPLICIT_NUM_SPLIT_RE = re.compile(
    r"(?:^|(?<=[\s；;。？?]))(?=(?:[（(]\s*\d+\s*[）)]|[①②③④⑤⑥⑦⑧⑨⑩]))|"
    r"(?:^|(?<=[\s；;。？?]))(?=\d+\s*[.)）](?!\d))"
)
_CONJ_SPLIT_RE = re.compile(
    r"[，,]\s*(?=并(?:说明|指出|解释|列出|给出|比较|分析|判断|交代|结合|估算|评估|计算))"
)


def split_subquestions(q_text: str) -> list[str]:
    text = " ".join(q_text.split()).strip()
    if not text:
        return []

    # 1. Explicit numbered subparts like (1)...(2)... or 1. ... 2. ...
    explicit = [p.strip(" ；;，,") for p in _EXPLICIT_NUM_SPLIT_RE.split(text) if p.strip(" ；;，,")]
    if len(explicit) >= 2:
        return explicit

    # 2. Split on question marks and semicolons (keeping delimiters on left).
    chunks = []
    cur = []
    for ch in text:
        cur.append(ch)
        if ch in "？?；;":
            piece = "".join(cur).strip()
            if piece:
                chunks.append(piece)
            cur = []
    tail = "".join(cur).strip()
    if tail:
        chunks.append(tail)

    # 3. Within each chunk, split on sentence periods `。` and merge pure context
    #    premises into the following ask.
    sentences = []
    for chunk in chunks:
        sub = [s.strip() for s in re.split(r"(?<=。)", chunk) if s.strip()]
        sentences.extend(sub)

    merged = []
    pending_context = ""
    for sent in sentences:
        has_ask = bool(_ASK_CUE_RE.search(sent))
        if not has_ask:
            pending_context = (pending_context + " " + sent).strip() if pending_context else sent
            continue
        if pending_context:
            sent = f"{pending_context} {sent}"
            pending_context = ""
        merged.append(sent)
    if pending_context:
        if merged:
            merged[-1] = f"{merged[-1]} {pending_context}"
        else:
            merged.append(pending_context)

    # 4. Split strong Chinese "，并说明/并指出/并解释..." clauses when both halves are substantial.
    final = []
    for part in merged:
        subparts = [s.strip() for s in _CONJ_SPLIT_RE.split(part) if s.strip()]
        if len(subparts) >= 2 and all(len(s) >= 4 for s in subparts):
            final.extend(subparts)
        else:
            final.append(part)

    return final


# ---------------------------------------------------------------------------
# D. Cross-Lingual STEM BM25 Retriever
# ---------------------------------------------------------------------------

_EN_TOKEN_RE = re.compile(r"[A-Za-z0-9]+(?:[._\-/+][A-Za-z0-9]+)*|[°µμ%℃]")
_ZH_WORD_RE = re.compile(r"[\u4e00-\u9fff]{2,}")


def _tokenize_doc(text: str) -> list[str]:
    tokens = []
    low = text.lower()
    for m in _EN_TOKEN_RE.finditer(low):
        tok = m.group()
        tokens.append(tok)
        if any(sep in tok for sep in ("-", "_", "/", "+")):
            for sub in re.split(r"[-_/+]", tok):
                if sub and sub != tok:
                    tokens.append(sub)
    for m in _ZH_WORD_RE.finditer(text):
        word = m.group()
        tokens.append(word)
        if len(word) > 2:
            for i in range(len(word) - 1):
                tokens.append(word[i:i + 2])
    return tokens


def _extract_query_terms(question: str) -> list[tuple[str, float]]:
    """Return weighted (term_or_phrase, weight) pairs from a Chinese/English question."""
    terms: dict[str, float] = {}

    def add(term: str, weight: float):
        t = term.strip().lower()
        if not t or t in _EN_STOPWORDS:
            return
        if len(t) == 1 and t.isalpha() and t not in ("l", "r", "a", "b", "s", "k"):
            return
        if t not in terms or weight > terms[t]:
            terms[t] = weight

    # 1. Direct alphanumeric/ASCII identifiers & numbers from question (high precision!).
    for m in _EN_TOKEN_RE.finditer(question):
        raw = m.group()
        low = raw.lower()
        is_code = bool(re.search(r"[A-Za-z]", raw) and re.search(r"\d", raw)) or (
            raw.isupper() and 1 <= len(raw) <= 6
        )
        add(low, 2.6 if is_code else 1.8)
        if any(sep in low for sep in ("-", "_", "/")):
            for sub in re.split(r"[-_/]", low):
                if len(sub) >= 2:
                    add(sub, 1.5)

    # 2. Cross-lingual STEM dictionary expansion (longest phrases first).
    for zh_key, en_list in ZH_EN_LEXICON.items():
        if zh_key in question:
            for rank, en_term in enumerate(en_list):
                w = 1.25 if rank == 0 else (1.0 if rank <= 2 else 0.8)
                add(en_term, w)

    # 3. Direct Chinese bigrams in case the paper itself contains Chinese terms.
    for m in _ZH_WORD_RE.finditer(question):
        word = m.group()
        if len(word) <= 4:
            add(word, 1.0)
        for i in range(len(word) - 1):
            add(word[i:i + 2], 0.6)

    return list(terms.items())


def rank_evidence_for_questions(case: dict, top_k: int = 8) -> dict[str, list[dict]]:
    paragraphs = case["paragraphs"]
    if not paragraphs:
        return {str(q["question_id"]): [] for q in case["questions"]}

    n_docs = len(paragraphs)
    docs_tokens = []
    docs_tf = []
    docs_raw_low = []
    df = Counter()

    for p in paragraphs:
        full_str = f"{p['paragraph_id']} {p['section']} {p['text']}"
        toks = _tokenize_doc(full_str)
        tf = Counter(toks)
        docs_tokens.append(toks)
        docs_tf.append(tf)
        docs_raw_low.append(full_str.lower())
        for t in tf:
            df[t] += 1

    avgdl = sum(len(t) for t in docs_tokens) / max(1, n_docs)
    k1 = 1.5
    b = 0.75

    def term_tf(doc_idx: int, qterm: str) -> int:
        tf_map = docs_tf[doc_idx]
        if " " in qterm:
            return docs_raw_low[doc_idx].count(qterm)
        exact = tf_map.get(qterm, 0)
        if exact:
            return exact
        # Lightweight prefix stem match for STEM stems like "photocataly", "densif", "anneal".
        if len(qterm) >= 4 and qterm.isascii() and qterm.isalpha():
            total = 0
            for tok, cnt in tf_map.items():
                if tok.startswith(qterm) and len(tok) <= len(qterm) + 6:
                    total += cnt
            return total
        return 0

    results = {}
    for q in case["questions"]:
        qid_str = str(q["question_id"])
        qterms = _extract_query_terms(q["question"])
        # Precompute df per query term
        q_dfs = {}
        for qt, _ in qterms:
            q_dfs[qt] = sum(1 for i in range(n_docs) if term_tf(i, qt) > 0)

        asks_refs = any(k in q["question"] for k in ("参考", "引用文献", "文献著录", "bibliography", "reference list"))
        scored = []
        for i, p in enumerate(paragraphs):
            dl = len(docs_tokens[i])
            score = 0.0
            matched = []
            for qt, weight in qterms:
                f = term_tf(i, qt)
                if f <= 0:
                    continue
                qdf = q_dfs[qt]
                idf = math.log((n_docs - qdf + 0.5) / (qdf + 0.5) + 1.0)
                bm25 = idf * (f * (k1 + 1.0)) / (f + k1 * (1.0 - b + b * dl / max(1.0, avgdl)))
                contribution = weight * bm25
                score += contribution
                matched.append((contribution, qt))
            if score > 0:
                sec_low = p["section"].lower()
                if not asks_refs and any(k in sec_low for k in ("reference", "bibliography", "acknowledg")):
                    score *= 0.2
                matched.sort(reverse=True)
                cues = [m[1] for m in matched[:4]]
                scored.append({
                    "paragraph_id": str(p["paragraph_id"]),
                    "section": p["section"],
                    "score": round(score, 2),
                    "cues": cues,
                })
        scored.sort(key=lambda x: (-x["score"], x["paragraph_id"]))
        results[qid_str] = scored[:top_k]
    return results


# ---------------------------------------------------------------------------
# E. Deterministic Scientific Risk Watchlist
# ---------------------------------------------------------------------------

_TABLE_MARKER_RE = re.compile(r"\btables?\b|\btab\.?\s*\d|表\s*\d", re.IGNORECASE)
_TABLE_PID_RE = re.compile(r"^(?:T|Tab(?:le)?)\d", re.IGNORECASE)
_NOTE_COMPANION_SEC_RE = re.compile(
    r"\b(?:notes?|footnotes?|errat(?:um|a)|corrections?|corrigend(?:um|a)|addend(?:um|a)|"
    r"remarks?|legends?|captions?)\b|表注|脚注|勘误|更正|附注",
    re.IGNORECASE,
)
_NOTE_COMPANION_PID_RE = re.compile(
    r"(?:^|[._-])(?:n\d+|fn\d+|note\d*|err\d*|corr\d*)$|^E\d|^(?:T|Tab)[Ss]?\d+(?:n\d*|fn\d*|note\d*)$",
    re.IGNORECASE,
)
_NOTE_COMPANION_TEXT_RE = re.compile(
    r"^[*†‡§#]*\s*(?:notes?|footnotes?|table\s+[Ss]?\d+\s+notes?|correction|erratum|errata|corrigendum)\b",
    re.IGNORECASE,
)
_TABLE_NUM_RE = re.compile(
    r"(?:\btable\s+|tab\.?\s*|表\s*)([Ss]?\d+)|^(?:T|Tab)([Ss]?\d+)(?:[^0-9]|$)",
    re.IGNORECASE,
)

_ERRATA_SEC_RE = re.compile(
    r"\b(?:corrections?\s+to|errat(?:um|a)|corrigend(?:um|a))\b|^\s*corrections?\s*$|勘误|更正",
    re.IGNORECASE,
)
_ERRATA_CUE_RE = re.compile(
    r"\b(?:erratum\s*:|errata\s*:|corrigendum|corrigenda|post-acceptance\s+erratum|"
    r"was\s+transcribed|transcribed\s+from|printed\s+in\s+error|published\s+in\s+error|"
    r"was\s+misprinted|misprinted\s+as|should\s+read|correction\s+to\s+(?:table|figure|section|note)|"
    r"replaces\s+the\s+(?:printed|original|earlier)|superseded\s+by\s+this)\b|勘误|更正说明|误录",
    re.IGNORECASE,
)
_LIMIT_CUE_RE = re.compile(
    r"\b(?:not measured|not reported|not evaluated|not tested|not assessed|"
    r"not determined|not recorded|not available|not performed|not conducted|"
    r"not investigated|omitted|omits|beyond the scope|future work|"
    r"did not measure|did not assess|did not evaluate|did not test|did not record|"
    r"no significant|limitations?|confound(?:ed|ing|er)?|non-randomized|"
    r"observational|cannot establish causal|(?:cannot|could not) be (?:carried over|determined|measured|evaluated|verified)|"
    r"unavailable|missing|unmeasured|unreported|no independent)\b",
    re.IGNORECASE,
)
_EXPLICIT_CONFLICT_RE = re.compile(
    r"\b(?:discrepanc(?:y|ies)|inconsistent|inconsistency|contrary to|"
    r"differs? from|contradict(?:s|ed|ing|ion)?|whereas\s+Table|however,\s*Table|"
    r"unlike\s+Table|conflicts? with|mismatch(?:ed)?)\b",
    re.IGNORECASE,
)

# Unit extraction for cross-section conflict radar (compound units first; supports "91.4 ± 1.8%").
_UNIT_VAL_RE = re.compile(
    r"(?<![A-Za-z0-9_.±])([+\-−]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?)"
    r"(?:\s*(?:±|\+/-)\s*\d+(?:\.\d+)?)?\s*"
    r"(ms/token|tokens/s|tok/s|min\^-1|min⁻¹|m²/g|m\^2/g|m2/g|mw/cm\^2|mw/cm²|"
    r"mg/l|g/l|µg/l|μg/l|%|mpa|gpa|kpa|pa|µm|μm|um|micrometres?|micrometers?|nm|mm|cm|"
    r"ppm|ppb|mins?|minutes?|min|hours?|hrs?|hr|h|"
    r"ms|ns|µs|μs|sec|s|°c|℃|ev|gib|gb|mb|mw|kw|w|mv|v|ma|"
    r"ghz|mhz|khz|hz|µl|μl|ul|ml|mg|kg|g|db|fps)(?![A-Za-z0-9_/\^⁻¹])",
    re.IGNORECASE,
)
_UNIT_NORM = {
    "µm": "µm", "μm": "µm", "um": "µm", "micrometre": "µm", "micrometres": "µm",
    "micrometer": "µm", "micrometers": "µm",
    "°c": "°C", "℃": "°C",
    "min": "min", "mins": "min", "minute": "min", "minutes": "min",
    "min^-1": "min^-1", "min⁻¹": "min^-1",
    "h": "h", "hr": "h", "hrs": "h", "hour": "h", "hours": "h",
    "s": "s", "sec": "s",
    "tok/s": "tok/s", "tokens/s": "tok/s",
    "µl": "µL", "μl": "µL", "ul": "µL",
    "µg/l": "µg/L", "μg/l": "µg/L",
    "µs": "µs", "μs": "µs",
    "m²/g": "m²/g", "m^2/g": "m²/g", "m2/g": "m²/g",
    "mw/cm^2": "mW/cm²", "mw/cm²": "mW/cm²",
    "mpa": "MPa", "gpa": "GPa", "kpa": "kPa", "pa": "Pa",
    "mg/l": "mg/L", "g/l": "g/L", "ev": "eV", "gib": "GiB",
}
_SALIENT_WORD_RE = re.compile(r"[A-Za-z][A-Za-z0-9\-]{2,}")
_PCT_METRIC_WORDS = frozenset({
    "removal", "degradation", "adsorption", "efficiency", "retention", "accuracy",
    "porosity", "elongation", "reduction", "saving", "savings", "error", "rate",
    "inhibition", "yield", "recovery", "mineralization", "leakage", "rejection",
    "drop", "gain", "increase", "decrease", "compression", "overhead", "retrieval",
})
_CONFLICT_BOUND_LEFT_RE = re.compile(
    r"(?:\b(?:over|above|exceeding|below|under|less\s+than|more\s+than|"
    r"greater\s+than|at\s+least|at\s+most|up\s+to|within|around|nearly|"
    r"approximately|about|>\s*=|<\s*=)\s*|[<>≤≥~≈×*]\s*)$",
    re.IGNORECASE,
)
_CONFLICT_RANGE_LEFT_RE = re.compile(
    r"(?:\d\s*[–—\-~]\s*|\d\s*(?:%|mpa|gpa|µm|μm|um|mm|nm|ms|ev|°c|℃|gib|gb|mg/l|µg/l)?\s+to\s+)$",
    re.IGNORECASE,
)
_CONFLICT_RANGE_RIGHT_RE = re.compile(
    r"^\s*(?:[–—\-~]\s*[+\-−]?\d|to\s+[+\-−]?\d)",
    re.IGNORECASE,
)
_CLAUSE_SEP_RE = re.compile(r"(?:[;|—]|,\s*(?:whereas|while|and|but)\b|\s+vs\.?\s+)", re.IGNORECASE)
_ENTITY_CODE_RE = re.compile(
    r"\b(?:[A-Za-z][A-Za-z0-9]*-[A-Za-z0-9\-]+|"
    r"[A-Z][a-z]?\s*[1-6][spdf]|"
    r"[A-Z][A-Za-z0-9]*\d+[A-Za-z0-9]*|"
    r"\d+[x×]|"
    r"AB|SR|HIP|BQ|IPA|CB|VB|TOC|XRD|XPS|SEM|EDS|EPR|ESR)\b"
)
_ENTITY_CODE_IGNORE = frozenset({
    "3D", "2D", "1D", "H2O", "CO2", "O2", "N2", "P1", "P2", "P3",
    "C0", "C60", "Ceq", "60", "10^7", "FP16", "BF16", "INT8", "INT4",
    "A100", "H100", "CUDA", "JSON", "HCF", "UTS", "YS", "TC", "KV",
})
_EXCLUSIVE_METRIC_GROUPS = (
    frozenset({"porosity", "pore", "void"}),
    frozenset({"residual", "stress"}),
    frozenset({"adsorption", "dark"}),
    frozenset({"removal", "degradation", "photocatalytic"}),
    frozenset({"inhibition", "scavenger", "quench"}),
    frozenset({"bandgap", "band", "cb", "vb", "conduction", "valence", "nhe", "mott-schottky"}),
    frozenset({"xps", "binding", "shift", "shifted", "peak"}),
    frozenset({"prefill"}),
    frozenset({"decode", "decoding"}),
)
_SECTION_NUM_REF_RE = re.compile(r"\bsection\s+(\d+(?:\.\d+)*)\b", re.IGNORECASE)
_DECREASE_ZH_RE = re.compile(
    r"(?:下降|降低|减少|降幅|跌幅|下跌|跌|减|落|低于|负|缩小|缩减|削减|下滑|减弱|衰退|损失|低|降)"
)


def _extract_table_numbers(pid_str: str, section: str, text: str, strict_header: bool = False) -> set[str]:
    nums = set()
    targets = (section, pid_str, text[:48]) if strict_header else (section, pid_str, text[:260])
    for target in targets:
        for m in _TABLE_NUM_RE.finditer(target):
            val = m.group(1) or m.group(2)
            if val:
                nums.add(val.upper())
    if strict_header and not nums:
        for m in _TABLE_NUM_RE.finditer(text[:260]):
            val = m.group(1) or m.group(2)
            if val:
                nums.add(val.upper())
    return nums


def _is_erratum_paragraph(pid_str: str, section: str, text: str) -> bool:
    if _ERRATA_SEC_RE.search(section):
        return True
    if re.match(r"^(?:erratum|errata|correction|corrigendum)\b", text.lstrip(), re.IGNORECASE):
        return True
    return bool(_ERRATA_CUE_RE.search(text))


def _is_note_companion(pid_str: str, section: str, text: str) -> bool:
    if _NOTE_COMPANION_SEC_RE.search(section):
        return True
    if _NOTE_COMPANION_PID_RE.search(pid_str):
        return True
    if _NOTE_COMPANION_TEXT_RE.match(text.lstrip()):
        return True
    return False


def _is_table_body(pid_str: str, section: str, text: str) -> bool:
    if _is_note_companion(pid_str, section, text) or _is_erratum_paragraph(pid_str, section, text):
        return False
    if _TABLE_MARKER_RE.search(section) or _TABLE_PID_RE.match(pid_str):
        return True
    return bool(re.match(r"^(?:Table|Tab\.)\s*[Ss]?\d+\s*[.:—–\-]", text.lstrip(), re.IGNORECASE))


def _decimal_places(num_str: str) -> int:
    s = num_str.replace(",", "")
    return len(s.split(".", 1)[1]) if "." in s else 0


def _to_decimal_safe(num_str: str) -> Decimal | None:
    try:
        d = Decimal(num_str.replace(",", "").replace("−", "-"))
        return d if d.is_finite() else None
    except InvalidOperation:
        return None


def _clause_window(sentence: str, start: int, end: int, radius: int = 65) -> str:
    left_bound = max(0, start - radius)
    right_bound = min(len(sentence), end + radius)
    for sep in _CLAUSE_SEP_RE.finditer(sentence):
        if sep.end() <= start and sep.end() > left_bound:
            left_bound = sep.end()
        elif sep.start() >= end and sep.start() < right_bound:
            right_bound = sep.start()
            break
    win = sentence[left_bound:right_bound].strip()
    if len(win) < 24:
        return sentence[max(0, start - 55):min(len(sentence), end + 55)]
    return win


def _exclusive_metric_mismatch(tok_a: set[str], tok_b: set[str]) -> bool:
    groups_a = {i for i, grp in enumerate(_EXCLUSIVE_METRIC_GROUPS) if tok_a & grp}
    groups_b = {i for i, grp in enumerate(_EXCLUSIVE_METRIC_GROUPS) if tok_b & grp}
    if not groups_a or not groups_b:
        return False
    # If both clauses specify domain metric heads and share NONE of them, they measure different quantities.
    return not bool(groups_a & groups_b)


def analyze_watchlist(case: dict) -> dict:
    paragraphs = case["paragraphs"]
    table_note_links: dict[str, list[str]] = {}
    table_body_pids: set[str] = set()
    errata_pids: set[str] = set()
    errata_hits: list[dict] = []
    limitations_hits: list[dict] = []
    explicit_discrepancies: list[dict] = []

    p_meta = []
    for idx, p in enumerate(paragraphs):
        pid_str = str(p["paragraph_id"])
        sec = p["section"]
        txt = p["text"]
        is_err = _is_erratum_paragraph(pid_str, sec, txt)
        is_note = _is_note_companion(pid_str, sec, txt) or is_err
        is_tbl = _is_table_body(pid_str, sec, txt)
        if is_tbl:
            table_body_pids.add(pid_str)
        tnums = _extract_table_numbers(pid_str, sec, txt, strict_header=(is_tbl or (is_note and not is_err)))
        p_meta.append((idx, pid_str, sec, txt, is_tbl, is_note, is_err, tnums))

        if is_err:
            errata_pids.add(pid_str)
            cues = list(dict.fromkeys(m.group().lower() for m in _ERRATA_CUE_RE.finditer(f"{sec} {txt}")))[:3]
            if not cues:
                cues = ["erratum/correction"]
            errata_hits.append({"paragraph_id": pid_str, "section": sec, "cues": cues})

        lim_cues = list(dict.fromkeys(m.group().lower() for m in _LIMIT_CUE_RE.finditer(f"{sec} {txt}")))[:3]
        if lim_cues:
            limitations_hits.append({"paragraph_id": pid_str, "section": sec, "cues": lim_cues})

        disc_cues = list(dict.fromkeys(m.group().lower() for m in _EXPLICIT_CONFLICT_RE.finditer(txt)))[:2]
        if disc_cues:
            explicit_discrepancies.append({"paragraph_id": pid_str, "section": sec, "cues": disc_cues})

    # Link each table body paragraph strictly to same-table notes/errata or directly adjacent note/footnote.
    for idx, pid_str, sec, _, is_tbl, _, _, tnums in p_meta:
        if not is_tbl:
            continue
        linked = []
        for j, other_pid, other_sec, _, _, other_note, other_err, other_tnums in p_meta:
            if j == idx or not other_note:
                continue
            if "figure" in other_sec.lower() and not other_err:
                continue
            same_table = bool(tnums and other_tnums and (tnums & other_tnums))
            adjacent_note = (not other_err) and abs(j - idx) == 1 and (not other_tnums or not tnums or bool(tnums & other_tnums))
            if same_table or adjacent_note:
                linked.append(other_pid)
        if linked:
            table_note_links[pid_str] = linked

    # Also link errata that explicitly name a numbered Section (e.g. "Section 3.2") to that prose paragraph.
    for _, err_pid, err_sec, err_txt, _, _, is_err, _ in p_meta:
        if not is_err:
            continue
        sec_refs = {m.group(1) for m in _SECTION_NUM_REF_RE.finditer(f"{err_sec} {err_txt[:320]}")}
        if not sec_refs:
            continue
        for _, target_pid, target_sec, _, is_tbl, is_note, target_err, _ in p_meta:
            if target_pid == err_pid or is_tbl or is_note or target_err:
                continue
            if any(re.search(rf"(?<!\d){re.escape(sr)}(?!\d)", target_sec) for sr in sec_refs):
                existing = table_note_links.setdefault(target_pid, [])
                if err_pid not in existing:
                    existing.append(err_pid)

    # Cross-section numeric divergence scanner (high precision: clause-bounded + anti-range/bound + entity check).
    mentions = []
    para_unit_vals: dict[tuple[str, str], set[Decimal]] = {}
    for p in paragraphs:
        pid_str = str(p["paragraph_id"])
        sec = p["section"] or pid_str
        if any(k in sec.lower() for k in ("reference", "bibliography", "acknowledg")):
            continue
        for sent in p["sentences"]:
            stxt = sent["quote"]
            for m in _UNIT_VAL_RE.finditer(stxt):
                # Skip "+/- X" or "± X" error-bar values captured standalone.
                prefix4 = stxt[max(0, m.start() - 4):m.start()]
                if "±" in prefix4 or "+/-" in prefix4:
                    continue
                raw_num = m.group(1)
                raw_unit = m.group(2).lower()
                val = _to_decimal_safe(raw_num)
                if val is None or val == 0:
                    continue
                norm_unit = _UNIT_NORM.get(raw_unit, raw_unit)
                para_unit_vals.setdefault((pid_str, norm_unit), set()).add(val)

                # Skip inequalities/bounds ("over 91%", "< 1.0%", "up to 118 µm") and ranges ("65–112 µm", "310 to 365 MPa").
                left24 = stxt[max(0, m.start() - 24):m.start()]
                right18 = stxt[m.end():min(len(stxt), m.end() + 18)]
                if _CONFLICT_BOUND_LEFT_RE.search(left24):
                    continue
                if _CONFLICT_RANGE_LEFT_RE.search(left24) or _CONFLICT_RANGE_RIGHT_RE.match(right18):
                    continue

                win = _clause_window(stxt, m.start(), m.end(), radius=65)
                local_tokens = {
                    (w[:-1] if len(w) >= 4 and w.endswith("s") and not w.endswith("ss") else w)
                    for raw_w in _SALIENT_WORD_RE.findall(win)
                    if (w := raw_w.lower()) not in _EN_STOPWORDS and w != raw_unit
                }
                local_codes = {
                    re.sub(r"\s+", " ", c).upper()
                    for c in _ENTITY_CODE_RE.findall(win)
                    if c.upper() not in _ENTITY_CODE_IGNORE and not c.isdigit()
                }
                mentions.append({
                    "pid": pid_str,
                    "section": sec,
                    "loc": sent["loc"],
                    "val": val,
                    "raw_num": raw_num,
                    "dp": _decimal_places(raw_num),
                    "unit": norm_unit,
                    "tokens": local_tokens,
                    "codes": local_codes,
                })

    pair_best: dict[tuple[str, str], tuple[float, dict]] = {}
    for i in range(len(mentions)):
        a = mentions[i]
        for j in range(i + 1, len(mentions)):
            b = mentions[j]
            if a["pid"] == b["pid"] or a["section"].casefold() == b["section"].casefold():
                continue
            if a["unit"] != b["unit"]:
                continue
            if a["val"] == b["val"]:
                continue
            # If either paragraph already states BOTH numbers for the same unit, it is a comparison/list, not a silent conflict.
            if b["val"] in para_unit_vals.get((a["pid"], a["unit"]), set()):
                continue
            if a["val"] in para_unit_vals.get((b["pid"], b["unit"]), set()):
                continue
            # Same sign & close magnitude (within 0.72x .. 1.38x) to filter unrelated quantities.
            if (a["val"] > 0) != (b["val"] > 0):
                continue
            hi = max(abs(a["val"]), abs(b["val"]))
            lo = min(abs(a["val"]), abs(b["val"]))
            if lo * Decimal("1.38") < hi:
                continue
            # Require at least 1.5% relative difference and exceed rounding tolerance.
            min_dp = min(a["dp"], b["dp"])
            tol = Decimal(10) ** (-min_dp) * Decimal("0.55")
            if abs(a["val"] - b["val"]) <= tol or (hi - lo) / hi < Decimal("0.015"):
                continue
            # Reject mismatched experimental entity/sample codes or mutually exclusive metric heads.
            if a["codes"] and b["codes"] and not (a["codes"] & b["codes"]):
                continue
            if _exclusive_metric_mismatch(a["tokens"], b["tokens"]):
                continue
            shared = a["tokens"] & b["tokens"]
            shared_codes = a["codes"] & b["codes"]
            if len(shared) < 2 and not (shared_codes and len(shared) >= 1):
                continue
            if a["unit"] == "%" and not (shared & _PCT_METRIC_WORDS):
                continue
            # Require high-signal section pair (both in abstract/table/results/erratum/conclusion).
            sec_a, sec_b = a["section"].lower(), b["section"].lower()
            high_signal_keys = ("abstract", "table", "result", "errat", "correction", "conclusion")
            if not (any(k in sec_a for k in high_signal_keys) and any(k in sec_b for k in high_signal_keys)):
                continue
            score = len(shared) + 2.5 * len(shared_codes)
            if any(k in sec_a + " " + sec_b for k in ("abstract", "table", "errat", "correction")):
                score += 2.0
            pair_key = tuple(sorted((a["pid"], b["pid"])))
            entry = {
                "p1": a["pid"],
                "p2": b["pid"],
                "loc1": a["loc"],
                "loc2": b["loc"],
                "v1": f"{a['raw_num']} {a['unit']}",
                "v2": f"{b['raw_num']} {b['unit']}",
                "val1": a["val"],
                "val2": b["val"],
                "unit": a["unit"],
                "shared": sorted(shared)[:4],
            }
            if pair_key not in pair_best or score > pair_best[pair_key][0]:
                pair_best[pair_key] = (score, entry)

    ranked_conflicts = [
        item for _, item in sorted(pair_best.values(), key=lambda x: -x[0])[:6]
    ]

    return {
        "table_note_links": table_note_links,
        "table_body_pids": sorted(table_body_pids),
        "errata_pids": sorted(errata_pids),
        "errata_hits": errata_hits,
        "limitations_hits": limitations_hits,
        "conflict_pairs": ranked_conflicts,
        "explicit_discrepancies": explicit_discrepancies,
    }


# ---------------------------------------------------------------------------
# F. Unified Reference Resolver & High-Precision Decimal Calculator
# ---------------------------------------------------------------------------

def resolve_ref(token, case: dict, loc: str) -> dict:
    """Resolve P_ID:N, P_ID:N-M, P_ID (whole paragraph), or R# into {paragraph_id, section, quote}."""
    if type(token) is int:
        tok = str(token)
    elif isinstance(token, str) and token.strip():
        tok = token.strip()
    else:
        raise ValueError(f"{loc} invalid source reference {token!r}")

    # 1. Exact primary sentence locator P_ID:N
    if tok in case["loc_refs"]:
        row = case["loc_refs"][tok]
        return {"paragraph_id": row["paragraph_id"], "section": row["section"], "quote": row["quote"]}

    # 2. Exact sentence span P_ID:N-M -> verbatim slice via original character offsets
    m_span = SPAN_REF_RE.match(tok)
    if m_span:
        pid_part, s_str, e_str = m_span.group(1), m_span.group(2), m_span.group(3)
        if pid_part in case["paragraph_by_str"]:
            para = case["paragraph_by_str"][pid_part]
            try:
                quote = slice_span(para["text"], para["spans"], int(s_str), int(e_str))
            except ValueError as exc:
                raise ValueError(f"{loc} invalid span reference {tok!r}: {exc}") from exc
            return {"paragraph_id": para["paragraph_id"], "section": para["section"], "quote": quote}

    # 3. Single locator with out-of-range index on a known paragraph -> clear diagnostic
    m_single = SINGLE_LOC_RE.match(tok)
    if m_single:
        pid_part, idx_str = m_single.group(1), m_single.group(2)
        if pid_part in case["paragraph_by_str"]:
            para = case["paragraph_by_str"][pid_part]
            raise ValueError(
                f"{loc} sentence index {idx_str} out of range for paragraph {pid_part!r} "
                f"(valid 1..{len(para['spans'])})"
            )

    # 4. Whole paragraph by exact paragraph_id
    if tok in case["paragraph_by_str"]:
        para = case["paragraph_by_str"][tok]
        return {"paragraph_id": para["paragraph_id"], "section": para["section"], "quote": para["text"]}

    # 5. Backward-compatible sequential locator R#
    if tok in case["refs"]:
        row = case["refs"][tok]
        return {"paragraph_id": row["paragraph_id"], "section": row["section"], "quote": row["quote"]}

    raise ValueError(f"{loc} unknown source reference {token!r}")


def expand_refs(items, groups: dict, case: dict, loc: str):
    """Expand mixed refs list (including @group_name) cleanly with cycle protection."""
    for token in as_list(items, f"{loc}.refs"):
        tok_s = token.strip() if isinstance(token, str) else token
        if isinstance(tok_s, str) and tok_s.startswith("@"):
            name = tok_s[1:]
            if name not in groups or not isinstance(groups[name], list) or not groups[name]:
                raise ValueError(f"{loc} unknown or empty source group {token!r}")
            for sub in groups[name]:
                sub_s = sub.strip() if isinstance(sub, str) else sub
                if isinstance(sub_s, str) and sub_s.startswith("@"):
                    raise ValueError(f"{loc} nested source group {sub!r} inside {token!r} is not allowed")
                yield resolve_ref(sub, case, loc)
        else:
            yield resolve_ref(token, case, loc)


def _bind_operand(value, case: dict, texts: dict, field: str):
    """Parse numeric operand; if dict, bind literal strictly to whole number in referenced passage."""
    evidence = None
    if isinstance(value, dict):
        ref = value.get("ref")
        if ref is None:
            raise ValueError(f"{field} missing operand reference 'ref'")
        row = resolve_ref(ref, case, field)
        raw_context = nonblank(value.get("context", row["quote"]), f"{field}.context")
        literal = nonblank(value.get("literal"), f"{field}.literal")
        try:
            context = verbatim_match(row["quote"], raw_context, flexible=True)
        except ValueError as exc:
            raise ValueError(f"{field}.context in {ref!r}: {exc}") from exc

        pid = row["paragraph_id"]
        paragraph = texts[(type(pid), pid)]
        norm_lit = literal.strip().replace(",", "").replace("−", "-")
        tokens = [
            (lo, hi)
            for lo, hi in numeric_spans(paragraph)
            if paragraph[lo:hi].replace(",", "").replace("−", "-") == norm_lit
        ]
        # Verify literal is a whole numeric token at EVERY occurrence of context in the full paragraph.
        start = paragraph.find(context)
        grounded = start >= 0
        while grounded and start >= 0:
            idx = bisect_left(tokens, (start,))
            grounded = idx < len(tokens) and tokens[idx][1] <= start + len(context)
            start = paragraph.find(context, start + 1)
        if not grounded:
            raise ValueError(
                f"{field} numeric literal {literal!r} not found as a whole number in {ref!r}'s selected text"
            )
        value = norm_lit
        evidence = {"paragraph_id": pid, "quote": context}

    if isinstance(value, bool) or value is None:
        raise ValueError(f"{field} needs a finite number")
    return Decimal(str(value).replace(",", "").replace("−", "-")), evidence


def calculate(values, field: str, case: dict, texts: dict):
    """High-precision Decimal calculation engine with optional source operand binding."""
    if values is None:
        return {}, {}
    if not isinstance(values, dict):
        raise ValueError(f"{field} needs an object")
    results, origins = {}, {}
    for key, spec in values.items():
        where = f"{field}.{key}"
        if not re.fullmatch(r"[a-zA-Z][a-zA-Z0-9_]{0,31}", key) or not isinstance(spec, dict):
            raise ValueError(f"{where} invalid calculation declaration")
        places = spec.get("places", 2)
        if type(places) is not int or not 0 <= places <= 12:
            raise ValueError(f"{where}.places must be an integer in 0..12")
        op = spec.get("op")
        try:
            sources = []
            if op in ("sum", "mean") and "values" in spec:
                raw_vals = as_list(spec["values"], f"{where}.values")
                if not raw_vals:
                    raise ValueError(f"{where}.values cannot be empty")
                nums = []
                for idx, item in enumerate(raw_vals):
                    n_val, src = _bind_operand(item, case, texts, f"{where}.values[{idx}]")
                    if not (n_val.is_finite() and abs(n_val.adjusted()) <= 300):
                        raise ValueError(f"{where} needs finite quantities")
                    nums.append(n_val)
                    if src is not None:
                        sources.append(src)
                with localcontext() as ctx:
                    ctx.prec = 50
                    total = sum(nums, Decimal(0))
                    n = total if op == "sum" else total / Decimal(len(nums))
                    if n == 0:
                        n = Decimal(0)
                    results[key] = format(n, f".{places}f")
                    origins[key] = sources
                continue

            a, a_src = _bind_operand(spec.get("a"), case, texts, f"{where}.a")
            b, b_src = _bind_operand(spec.get("b"), case, texts, f"{where}.b")
            if not all(x.is_finite() and abs(x.adjusted()) <= 300 for x in (a, b)):
                raise ValueError(f"{where} needs finite quantities")
            with localcontext() as ctx:
                ctx.prec = 50
                if op == "difference":
                    n = a - b
                elif op == "abs_diff":
                    n = abs(a - b)
                elif op == "sum":
                    n = a + b
                elif op == "mean":
                    n = (a + b) / Decimal(2)
                elif op == "product":
                    n = a * b
                elif op in ("ratio", "percent"):
                    if b == 0:
                        raise ValueError(f"{where} denominator b is zero")
                    n = (a / b) * (Decimal(100) if op == "percent" else Decimal(1))
                elif op in ("drop_pct", "change_pct", "fold_change"):
                    if a == 0:
                        raise ValueError(f"{where} reference a is zero")
                    if op == "drop_pct":
                        n = ((a - b) / a) * Decimal(100)
                    elif op == "change_pct":
                        n = ((b - a) / a) * Decimal(100)
                    else:
                        n = b / a
                else:
                    raise ValueError(f"{where} unknown op {op!r}")
                if n == 0:
                    n = Decimal(0)
                results[key] = format(n, f".{places}f")
                origins[key] = [e for e in (a_src, b_src) if e is not None]
        except InvalidOperation as exc:
            raise ValueError(f"{where} operands must be valid numbers in consistent units") from exc
    return results, origins


def fill_text(value, field: str, numbers: dict, check_markers: bool = False) -> str:
    text = nonblank(value, field)
    if not numbers and not check_markers:
        return text

    def substitute(match):
        name = match.group(1)
        if name not in numbers:
            raise ValueError(f"{field} unknown calculation {name!r}")
        return numbers[name]

    return MARKER.sub(substitute, text)


# ---------------------------------------------------------------------------
# G. Draft Materializer & Strict Formal Verifier
# ---------------------------------------------------------------------------

def _normalize_enum(raw, valid_tuple, aliases, field: str, draft: bool, auto_fixes: list[str]) -> str:
    if raw in valid_tuple:
        return raw
    if draft and isinstance(raw, str):
        key = re.sub(r"[\s\-]+", "_", raw.strip().lower())
        if key in valid_tuple:
            auto_fixes.append(f"{field}: {raw!r} -> {key!r}")
            return key
        if key in aliases:
            fixed = aliases[key]
            auto_fixes.append(f"{field}: {raw!r} -> {fixed!r}")
            return fixed
    raise ValueError(f"{field} must be one of {', '.join(valid_tuple)} (got {raw!r})")


def _resolve_pid(pid, texts: dict, paragraph_by_str: dict, loc: str, draft: bool, auto_fixes: list[str]):
    if type(pid) in (str, int) and (type(pid), pid) in texts:
        return pid
    if draft and type(pid) in (str, int):
        s = str(pid).strip()
        if s in paragraph_by_str:
            real_pid = paragraph_by_str[s]["paragraph_id"]
            auto_fixes.append(f"{loc}.paragraph_id: {pid!r} -> {real_pid!r}")
            return real_pid
    raise ValueError(f"{loc} unknown paragraph {pid!r}")


def materialize_claim(case, texts, claim, qid, pos, numbers, origins, groups, draft, auto_fixes):
    loc = f"{qid}.claims[{pos - 1}]"
    if not isinstance(claim, dict):
        raise ValueError(f"{loc} needs an object")
    cid = nonblank(claim.get("claim_id", f"{qid}-c{pos}" if draft else None), f"{loc}.claim_id")
    kind = _normalize_enum(claim.get("kind"), KINDS, KIND_ALIASES, f"{loc}.kind", draft, auto_fixes)
    raw_text = nonblank(claim.get("text"), f"{loc}.text")
    text = fill_text(raw_text, f"{loc}.text", numbers, check_markers=draft)
    computed = MARKER.findall(raw_text) if numbers else []
    if computed and kind != "inferred":
        raise ValueError(f"{loc} a calculation performed for this answer must have kind='inferred'")

    if not draft and "refs" in claim:
        raise ValueError(f"{loc} formal result must use 'evidence', not draft 'refs'")

    evidence = []
    if draft and "refs" in claim and claim["refs"] is not None:
        for source in expand_refs(claim["refs"], groups, case, loc):
            evidence.append({"paragraph_id": source["paragraph_id"], "quote": source["quote"]})

    if "evidence" in claim and claim["evidence"] is not None:
        for item in as_list(claim["evidence"], f"{loc}.evidence"):
            if not isinstance(item, dict):
                raise ValueError(f"{loc} invalid evidence item")
            pid = _resolve_pid(
                item.get("paragraph_id"), texts, case["paragraph_by_str"], loc, draft, auto_fixes
            )
            quote = nonblank(item.get("quote"), f"{loc}.{pid}.quote")
            try:
                literal = verbatim_match(texts[(type(pid), pid)], quote, flexible=draft)
            except ValueError as exc:
                raise ValueError(f"{loc} paragraph {pid!r}: {exc}") from exc
            evidence.append({"paragraph_id": pid, "quote": literal})
    elif not draft:
        raise ValueError(f"{loc}.evidence needs a list")

    for key in computed:
        for source in origins.get(key, []):
            if not any(
                type(e["paragraph_id"]) is type(source["paragraph_id"])
                and e["paragraph_id"] == source["paragraph_id"]
                and source["quote"] in e["quote"]
                for e in evidence
            ):
                evidence.append(source)

    if not evidence:
        raise ValueError(f"{loc} a stated claim needs source evidence")

    unique = {}
    for e in evidence:
        ukey = (type(e["paragraph_id"]), e["paragraph_id"], e["quote"])
        if ukey not in unique:
            unique[ukey] = e
    return {"claim_id": cid, "text": text, "kind": kind, "evidence": list(unique.values())}


def materialize_row(case, texts, row, groups, draft, auto_fixes, calc_values_by_q):
    qid = row["question_id"]
    status = _normalize_enum(row.get("status"), STATES, STATUS_ALIASES, f"{qid}.status", draft, auto_fixes)
    numbers, origins = calculate(row.get("calc"), f"{qid}.calc", case, texts) if draft else ({}, {})
    if numbers:
        calc_values_by_q[str(qid)] = set(numbers.values())
    raw_answer = nonblank(row.get("answer"), f"{qid}.answer")
    answer = fill_text(raw_answer, f"{qid}.answer", numbers, check_markers=draft)

    raw_conditions = row.get("conditions", [] if draft else None)
    conditions = as_list(raw_conditions, f"{qid}.conditions")
    raw_missing = row.get("unanswered_parts", [] if draft else None)
    missing = as_list(raw_missing, f"{qid}.unanswered_parts")
    for field_name, vals in (("conditions", conditions), ("unanswered_parts", missing)):
        for val in vals:
            if not ((isinstance(val, str) and val.strip()) or (isinstance(val, dict) and val)):
                raise ValueError(f"{qid}.{field_name} contains an empty or invalid entry")

    if status == "answered" and missing:
        raise ValueError(f"{qid} an answered item declares unfinished subparts; reconcile status with content")
    if status in ("partial", "insufficient_evidence", "input_error") and not missing:
        raise ValueError(f"{qid} describe which part remains unanswered and why in unanswered_parts")

    raw_claims = as_list(row.get("claims", [] if draft else None), f"{qid}.claims")
    claims = [
        materialize_claim(case, texts, c, qid, i, numbers, origins, groups, draft, auto_fixes)
        for i, c in enumerate(raw_claims, 1)
    ]
    if numbers:
        in_claims = {s for c in raw_claims if isinstance(c, dict) and isinstance(c.get("text"), str)
                     for s in MARKER.findall(c["text"])}
        missing_calc = set(MARKER.findall(raw_answer)) - in_claims
        if missing_calc:
            raise ValueError(f"{qid} link the answer's calculation {sorted(missing_calc)} in an inferred claim")
    if len({c["claim_id"] for c in claims}) != len(claims):
        raise ValueError(f"{qid} repeated claim_id")
    if status in ("answered", "partial") and not claims:
        raise ValueError(f"{qid} a supported answer needs at least one locatable claim")
    return {
        "question_id": qid,
        "answer": answer,
        "conditions": conditions,
        "status": status,
        "claims": claims,
        "unanswered_parts": missing,
    }


def _section_represented(sec: str, read_sections: list[str]) -> bool:
    prefix = f"{sec} ("
    return any(entry == sec or entry.startswith(prefix) for entry in read_sections)


def _reconcile_coverage(case, data, answers_by_q, state, draft: bool, auto_fixes: list[str]) -> dict:
    all_sections = list(dict.fromkeys(p["section"] for p in case["paragraphs"] if p["section"]))
    cited_pids: set[str] = set()
    cited_sections = []
    for row in answers_by_q.values():
        for c in row["claims"]:
            for e in c["evidence"]:
                cited_pids.add(str(e["paragraph_id"]))
                p = case["paragraph_map"].get((type(e["paragraph_id"]), e["paragraph_id"]))
                if p and p["section"] and p["section"] not in cited_sections:
                    cited_sections.append(p["section"])

    raw_cov = data.get("coverage")
    if draft and (raw_cov is None or (isinstance(raw_cov, dict) and not raw_cov)):
        read_pids = set(state.get("read_paragraphs", [])) if state else set()
        read_pids.update(cited_pids)
        read_secs, unread_secs = _summarize_section_coverage(case, read_pids)
        if not case["paragraphs"] and not unread_secs:
            unread_secs = [{"section": "论文原文", "reason": "输入缺少可读原文"}]
        if not read_secs and not all_sections and any(r["claims"] for r in answers_by_q.values()):
            read_secs = ["Full text"]
        auto_fixes.append("coverage: auto-populated truthfully from reading state")
        return {"read_sections": read_secs, "unread_sections": unread_secs}

    if not isinstance(raw_cov, dict) or not raw_cov:
        raise ValueError("coverage needs an object describing actual reading scope and gaps")

    cov = dict(raw_cov)
    read_sections = list(as_list(cov.get("read_sections"), "coverage.read_sections"))
    if draft and "unread_sections" not in cov:
        cov["unread_sections"] = []
    unread = list(as_list(cov.get("unread_sections"), "coverage.unread_sections"))

    for name in read_sections:
        nonblank(name, "coverage.read_sections entry")
    for entry in unread:
        if isinstance(entry, dict):
            nonblank(entry.get("section"), "coverage.unread_sections.section")
            nonblank(entry.get("reason"), "coverage.unread_sections.reason")
        else:
            nonblank(entry, "coverage.unread_sections entry (name and reason)")

    if draft:
        added = []
        for sec in cited_sections:
            if not _section_represented(sec, read_sections):
                read_sections.append(sec)
                added.append(sec)
        if added:
            unread = [
                u for u in unread
                if (u.get("section") if isinstance(u, dict) else u) not in added
            ]
            auto_fixes.append(f"coverage.read_sections: appended cited section(s) {added}")
        if not read_sections and not all_sections and any(r["claims"] for r in answers_by_q.values()):
            read_sections = ["Full text"]
            auto_fixes.append("coverage.read_sections: populated for unsectioned paper")
        cov["read_sections"] = read_sections
        cov["unread_sections"] = unread

    if not cov["read_sections"] and any(r["claims"] for r in answers_by_q.values()):
        raise ValueError("coverage.read_sections is empty although source-grounded claims were made")
    return cov


def assemble(case: dict, data, draft: bool, state: dict | None = None):
    """Validate and materialize a draft (draft=True) or formal result (draft=False).

    Returns (result_dict, auto_fixes_list, calc_values_by_q).
    """
    if not isinstance(data, dict):
        raise ValueError("expected a JSON object")
    if draft and "source_key" in data and data["source_key"] != case["source_key"]:
        raise ValueError("source_key differs from this case; re-inspect the current paper before building")

    groups = data.get("source_groups", {}) if draft else {}
    if not isinstance(groups, dict):
        raise ValueError("source_groups needs an object mapping group names to ref lists")

    for name in IDENTITY:
        if (not draft or name in data) and (
            type(data.get(name)) is not type(case[name]) or data.get(name) != case[name]
        ):
            raise ValueError(f"{name} differs from the supplied case")

    qids = [q["question_id"] for q in case["questions"]]
    qid_keys = {(type(q), q) for q in qids}
    texts = {(type(p["paragraph_id"]), p["paragraph_id"]): p["text"] for p in case["paragraphs"]}

    auto_fixes: list[str] = []
    calc_values_by_q: dict[str, set[str]] = {}
    issues, answers, seen = [], {}, set()

    for i, row in enumerate(as_list(data.get("answers"), "answers")):
        qid = row.get("question_id") if isinstance(row, dict) else None
        qkey = (type(qid), qid)
        if type(qid) not in (str, int) or qkey not in qid_keys:
            issues.append(f"answers[{i}].question_id {qid!r} not in this case")
            continue
        if qkey in seen:
            issues.append(f"duplicate question {qid!r}")
            continue
        seen.add(qkey)
        try:
            answers[qkey] = materialize_row(case, texts, row, groups, draft, auto_fixes, calc_values_by_q)
        except ValueError as exc:
            issues.append(str(exc))

    issues.extend(f"missing question {q!r}" for q in qids if (type(q), q) not in seen)
    if issues:
        raise ValueError("\n".join(issues[:12]))

    coverage = _reconcile_coverage(case, data, answers, state, draft, auto_fixes)
    result = {
        **{k: case[k] for k in IDENTITY},
        "answers": [answers[(type(q), q)] for q in qids],
        "coverage": coverage,
    }
    return result, auto_fixes, calc_values_by_q


# ---------------------------------------------------------------------------
# H. 6 Surgical Soft Scientific Advisories (Zero False Positives)
# ---------------------------------------------------------------------------

_STRUCTURAL_MASK_RE = re.compile(
    r"(?:"
    r"\b(?:Fig(?:ure)?s?|Tables?|Tabs?|Eqs?|Secs?|Sections?|Refs?|Panels?|Notes?|"
    r"Steps?|Groups?|Sockets?|Channels?|Runs?|Lots?|Layers?|Stages?|Cases?|Versions?|No)\.?\s*\d+(?:[.\-]\d+)*(?:\([A-Za-z0-9]+\))?\b"
    r"|(?<![A-Za-z0-9])[A-Za-z]{1,4}\d+(?:[._\-][A-Za-z0-9]+)*(?:\([A-Za-z0-9]+\))?"
    r"|(?:表|图|式|第|步|组|问|节|章|批|次|类|型|号|阶段|通道|端口|插口|面板|分表|附注|表注|脚注|注)\s*\d+(?:[.\-]\d+)*(?:\([A-Za-z0-9]+\))?"
    r"|(?<![A-Za-z0-9_.])\d+(?:\.\d+)*\s*(?:小节|节|章|部分)"
    r"|(?<=[A-Za-z])\^[+\-−]?\d+"
    r"|\b\d+\.\d+\.\d+\b"
    r")",
    re.IGNORECASE,
)
_MEAS_UNIT_AFTER_RE = re.compile(
    r"^\s*(?:"
    r"(?:%|‰|°C|℃|件|倍|次|个|小时|分钟|h⁻¹|min⁻¹|m²/g|mW/cm²)"
    r"|(?:(?i:LMH/bar|tokens/s|tok/s|ms/token|m\^2/g|m2/g|mW/cm\^2|min\^-1|h\^-1|"
    r"mg/L|g/L|µg/L|μg/L|MPa|GPa|kPa|Pa|µm|μm|um|nm|mm|cm|ppm|ppb|"
    r"min|ms|ns|µs|μs|hr|eV|mV|mA|mW|kW|GHz|MHz|kHz|Hz|GiB|GB|MB|µL|μL|mL|mg|kg)|"
    r"K|V|W|A|h|s|g)(?![A-Za-z])"
    r")"
)
_PROMINENT_MEAS_RE = re.compile(
    r"(?<![A-Za-z0-9_.])([+\-−]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?)\s*"
    r"(%|‰|°C|℃|件|倍|小时|分钟|h⁻¹|min⁻¹|m²/g|mW/cm²|"
    r"(?:(?i:LMH/bar|tokens/s|tok/s|ms/token|m\^2/g|m2/g|mW/cm\^2|min\^-1|h\^-1|"
    r"mg/L|g/L|µg/L|μg/L|MPa|GPa|kPa|Pa|µm|μm|um|nm|mm|cm|ppm|ppb|"
    r"min|ms|ns|µs|μs|hr|eV|mV|mA|mW|kW|GHz|MHz|kHz|Hz|GiB|GB|MB|µL|μL|mL|mg|kg)|"
    r"K|V|W|h)(?![A-Za-z]))"
    r"|(?<![A-Za-z0-9_.])([+\-−]\d+\.\d+)"
)
_CALC_PATTERN_RE = re.compile(
    r"\d+(?:\.\d+)?\s*[+\-−×*/÷]\s*\d+(?:\.\d+)?%?\s*[)）]?\s*[=＝]|"
    r"(?:相对降幅|相对减少|相比减少|相比下降|差值|折合|换算得|计算得|求得|相减得|净差)\s*(?:为|达|约|是|=|＝)?\s*[+\-−]?\d|"
    r"推算(?:得|出|为)"
)
_DEDUCTIVE_CUE_RE = re.compile(
    r"由此推断|由此可见|无法归因|不能归因|不能推出因果|无法确定因果|因此无法判定|据此可知|故不能|由此得出"
)
_SPECULATION_QUOTE_RE = re.compile(
    r"\b(?:may be|might be|could be|possibly|perhaps|speculat(?:e|es|ed|ing|ion)|"
    r"suggests? that|hypothesiz(?:e|es|ed)|likely due to|presumably|probably|"
    r"we speculate|we hypothesize|is likely to|are likely to)\b",
    re.IGNORECASE,
)
_ATTRIBUTION_ZH_RE = re.compile(
    r"作者认为|作者推测|作者提出|作者解释|作者指出|作者假设|作者(?:将.{0,30})?归因|作者推断|作者猜测|作者称|"
    r"原文认为|原文解释|原文推测|原文指出|论文认为|论文解释|论文推测|论文指出|文中认为|文中推测|文中指出|文中归因|被解释为"
)
_QUANT_OR_COMP_ZH_RE = re.compile(
    r"(?:\d+(?:\.\d+)?\s*(?:%|µm|μm|nm|mm|MPa|GPa|mg/L|LMH/bar|tokens/s|tok/s|min|ms|ns|h|s|°C|℃|K|eV|µL|mL|mg|g|件|倍))|"
    r"高于|低于|减少|增加|降幅|增幅|优于|差值|显著|折合|台阶|时差|偏置"
)
_SUPERSCRIPT_TRANS = str.maketrans("⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻", "0123456789+-")


def _extract_quote_decimals(quotes: list[str]) -> set[Decimal]:
    nums: set[Decimal] = set()
    for q in quotes:
        q_norm = q.replace("+/-", " ± ")
        q_sup = q_norm.translate(_SUPERSCRIPT_TRANS)
        for m in SCI_NOT_RE.finditer(q_sup):
            base = _to_decimal_safe(m.group(1))
            exp = _to_decimal_safe(m.group(2))
            if base is not None and exp is not None and abs(exp) <= 30:
                nums.add(base * (Decimal(10) ** int(exp)))
        for m in NUMBER_RE.finditer(q_norm):
            raw = m.group()
            d = _to_decimal_safe(raw)
            if d is None:
                continue
            nums.add(d)
            # If hyphenated range/compound like "10-20" or "20-min", also retain unsigned magnitude.
            if raw[0] in ("-", "−") and m.start() > 0 and (
                q_norm[m.start() - 1].isdigit()
                or q_norm[m.start() - 1].isalpha()
                or q_norm[m.start() - 1] in "/~–—"
            ):
                nums.add(abs(d))
        if re.search(r"\b(?:zero|none|no\s+\w+\s+were)\b", q_norm, re.IGNORECASE):
            nums.add(Decimal(0))
        if re.search(r"\b(?:one|single)\b", q_norm, re.IGNORECASE):
            nums.add(Decimal(1))
    return nums


def _extract_reported_claim_numbers(text: str, calc_vals: set[Decimal]) -> list[tuple[str, Decimal, int]]:
    norm = text.replace("+/-", " ± ")
    masked = _STRUCTURAL_MASK_RE.sub(lambda m: " " * len(m.group()), norm)
    found = []
    seen = set()
    for m in NUMBER_RE.finditer(masked):
        raw = m.group()
        d = _to_decimal_safe(raw)
        if d is None:
            continue
        if d in calc_vals:
            continue
        after = masked[m.end():m.end() + 14]
        has_unit = bool(_MEAS_UNIT_AFTER_RE.match(after))
        has_sign_or_dec = ("." in raw) or (raw[0] in ("+", "-", "−"))
        # Ignore 4-digit years 1950..2035 unless followed by a measurement unit.
        if not has_unit and not has_sign_or_dec and raw.isdigit() and 1950 <= int(raw) <= 2035:
            continue
        # Ignore small standalone integers 0..9 without unit, decimal, or sign.
        if not has_unit and not has_sign_or_dec and raw.isdigit() and 0 <= int(raw) <= 9:
            continue
        if d not in seen:
            seen.add(d)
            found.append((raw, d, m.start()))
    return found


def audit_result(
    case: dict,
    result: dict,
    calc_values_by_q: dict[str, set[str]] | None = None,
    state: dict | None = None,
) -> list[str]:
    """Run surgical soft scientific advisories. Never blocks output; capped at 6 lines."""
    calc_values_by_q = calc_values_by_q or {}
    watchlist = analyze_watchlist(case)
    table_note_links = watchlist["table_note_links"]
    table_body_set = set(watchlist.get("table_body_pids", []))
    errata_set = set(watchlist["errata_pids"])
    conflict_pairs = watchlist["conflict_pairs"]

    # Build reverse map from non-erratum table footnotes back to primary table bodies.
    note_to_tables: dict[str, list[str]] = {}
    for t_pid, notes in table_note_links.items():
        if t_pid not in table_body_set:
            continue
        for n_pid in notes:
            if n_pid not in errata_set:
                note_to_tables.setdefault(n_pid, []).append(t_pid)

    # Track already-covered table-note pairs so advisory 6 doesn't duplicate advisory 2.
    covered_links = {
        tuple(sorted((t, n)))
        for t, notes in table_note_links.items()
        for n in notes
    }

    advisories: list[tuple[int, str]] = []  # (priority, line)

    for row in result["answers"]:
        qid = str(row["question_id"])
        status = row["status"]
        claims = row["claims"]
        q_calc_decs = {
            d for s in calc_values_by_q.get(qid, set())
            if (d := _to_decimal_safe(s)) is not None
        }

        cited_pids = {str(e["paragraph_id"]) for c in claims for e in c["evidence"]}
        q_claim_ans_nums = _extract_quote_decimals([row["answer"]] + [c["text"] for c in claims])
        q_ev_nums = _extract_quote_decimals([e["quote"] for c in claims for e in c["evidence"]])

        # 1. reported_number_fidelity
        for c in claims:
            if c["kind"] != "reported":
                continue
            ev_nums = _extract_quote_decimals([e["quote"] for e in c["evidence"]])
            claim_nums = _extract_reported_claim_numbers(c["text"], q_calc_decs)
            missing_nums = []
            norm_text = c["text"].replace("+/-", " ± ")
            for raw, d, pos in claim_nums:
                if d in ev_nums:
                    continue
                # Accept unsigned positive magnitude when quote states -d and Chinese claim explicitly denotes decrease.
                if d > 0 and (-d) in ev_nums:
                    prefix_zh = norm_text[max(0, pos - 24):pos]
                    if _DECREASE_ZH_RE.search(prefix_zh):
                        continue
                missing_nums.append(raw)
            if missing_nums:
                advisories.append((
                    1,
                    f"[AUDIT][reported_number_fidelity] {qid}/{c['claim_id']}: "
                    f"reported claim mentions {missing_nums[:4]} absent from its evidence quotes; "
                    f"verify verbatim value or mark kind='inferred'."
                ))

        # 2. table_note_pairing (bi-directional: Table -> Note/Erratum AND Footnote -> Primary Table)
        warned_tables = set()
        for t_pid in sorted(cited_pids):
            notes = table_note_links.get(t_pid)
            if not notes or t_pid in warned_tables:
                continue
            missed_errata = [n for n in notes if n in errata_set and n not in cited_pids]
            if missed_errata:
                warned_tables.add(t_pid)
                advisories.append((
                    2,
                    f"[AUDIT][table_note_pairing] {qid}: cites {t_pid} without linked "
                    f"correction/erratum {missed_errata}; verify scale, unit, or value revisions."
                ))
            elif not any(n in cited_pids for n in notes):
                warned_tables.add(t_pid)
                advisories.append((
                    2,
                    f"[AUDIT][table_note_pairing] {qid}: cites table {t_pid} without linked "
                    f"note/footnote {notes}; check whether notes qualify conditions or units."
                ))

        for n_pid in sorted(cited_pids):
            parent_tables = note_to_tables.get(n_pid)
            if parent_tables and not any(t in cited_pids for t in parent_tables):
                advisories.append((
                    2,
                    f"[AUDIT][table_note_pairing] {qid}: cites table footnote {n_pid} without primary "
                    f"table {parent_tables}; cite the primary table alongside its footnotes for tabulated metrics."
                ))

        # 3. kind_and_speculation_hygiene
        for c in claims:
            if c["kind"] != "reported":
                continue
            if _CALC_PATTERN_RE.search(c["text"]) or _DEDUCTIVE_CUE_RE.search(c["text"]):
                advisories.append((
                    4,
                    f"[AUDIT][kind_and_speculation_hygiene] {qid}/{c['claim_id']}: "
                    f"marked 'reported' but contains calculation/deduction phrasing; consider kind='inferred'."
                ))
            else:
                spec_hit = any(_SPECULATION_QUOTE_RE.search(e["quote"]) for e in c["evidence"])
                if spec_hit and not _ATTRIBUTION_ZH_RE.search(c["text"]):
                    advisories.append((
                        4,
                        f"[AUDIT][kind_and_speculation_hygiene] {qid}/{c['claim_id']}: "
                        f"cites hedged/speculative text without explicit Chinese attribution (e.g. 作者认为/原文推测)."
                    ))

        # 4. conditions_completeness
        if status in ("answered", "partial") and not row["conditions"]:
            if _QUANT_OR_COMP_ZH_RE.search(row["answer"]):
                advisories.append((
                    5,
                    f"[AUDIT][conditions_completeness] {qid}: status={status!r} reports quantitative/comparative "
                    f"results with conditions=[]; list experimental conditions, objects, or scope."
                ))

        # 5. answer_claim_consistency
        if claims:
            claim_and_ev_nums = _extract_quote_decimals(
                [c["text"] for c in claims] + [e["quote"] for c in claims for e in c["evidence"]]
            )
            masked_ans = _STRUCTURAL_MASK_RE.sub(
                lambda m: " " * len(m.group()), row["answer"].replace("+/-", " ± ")
            )
            ungrounded = []
            seen_u = set()
            for m in _PROMINENT_MEAS_RE.finditer(masked_ans):
                raw_n = m.group(1) or m.group(3)
                unit_s = m.group(2) or ""
                d = _to_decimal_safe(raw_n)
                if d is None or d in claim_and_ev_nums or (-d) in claim_and_ev_nums or d in seen_u:
                    continue
                seen_u.add(d)
                ungrounded.append(f"{raw_n}{unit_s}".strip())
            if ungrounded:
                advisories.append((
                    3,
                    f"[AUDIT][answer_claim_consistency] {qid}: answer mentions {ungrounded[:4]} "
                    f"not present in any claim text or evidence quote; ground headline values in claims."
                ))

        # 6. conflict_coverage (precision-scoped & deduplicated per conflicting value pair)
        warned_conflict_vals: set[tuple[Decimal, Decimal, str]] = set()
        for pair in conflict_pairs:
            p1, p2 = pair["p1"], pair["p2"]
            if tuple(sorted((p1, p2))) in covered_links:
                continue
            if (p1 in cited_pids) ^ (p2 in cited_pids):
                if p1 in cited_pids:
                    cited_one, other_one = p1, p2
                    val_cited, val_other = pair["val1"], pair["val2"]
                else:
                    cited_one, other_one = p2, p1
                    val_cited, val_other = pair["val2"], pair["val1"]
                # If the model already cited the authoritative erratum/correction,
                # do not warn about omitting the superseded printed note/passage.
                if cited_one in errata_set and other_one not in errata_set:
                    continue
                # Only warn if this question actually discusses the cited conflicting figure.
                if val_cited not in q_claim_ans_nums and abs(val_cited) not in q_claim_ans_nums:
                    continue
                # If this question already cites/mentions the counterpart figure via another paragraph, skip.
                if val_other in q_ev_nums or val_other in q_claim_ans_nums:
                    continue
                ckey = (val_cited, val_other, pair["unit"])
                if ckey in warned_conflict_vals:
                    continue
                warned_conflict_vals.add(ckey)
                advisories.append((
                    6,
                    f"[AUDIT][conflict_coverage] {qid}: cites {cited_one} without checking potential "
                    f"cross-section counterpart {other_one} ({pair['v1']} vs {pair['v2']}); verify consistency."
                ))

    # Optional coverage alignment check against --state when inspect ran in targeted mode.
    if state and state.get("inspect_mode") == "targeted":
        all_cited_pids = {
            str(e["paragraph_id"])
            for row in result["answers"]
            for c in row["claims"]
            for e in c["evidence"]
        }
        tracked_pids = set(state.get("read_paragraphs", [])) | all_cited_pids
        sec_to_pids: dict[str, list[str]] = {}
        for p in case["paragraphs"]:
            if p["section"]:
                sec_to_pids.setdefault(p["section"], []).append(str(p["paragraph_id"]))
        claimed_read = result.get("coverage", {}).get("read_sections", [])
        unverified = [
            sec for sec in claimed_read
            if sec in sec_to_pids and not any(pid in tracked_pids for pid in sec_to_pids[sec])
        ]
        if unverified:
            advisories.append((
                6,
                f"[AUDIT][coverage_alignment] coverage.read_sections lists unread/uncited section(s) "
                f"{unverified[:4]} not recorded in session --state; align read_sections/unread_sections truthfully."
            ))

    advisories.sort(key=lambda x: x[0])
    # Deduplicate and cap at 6 lines.
    dedup = []
    seen_lines = set()
    for _, line in advisories:
        if line not in seen_lines:
            seen_lines.add(line)
            dedup.append(line)
        if len(dedup) >= 6:
            break
    return dedup


# ---------------------------------------------------------------------------
# I. 5 Subcommands
# ---------------------------------------------------------------------------

def _format_paragraph_block(para: dict) -> list[str]:
    sec = para["section"]
    header = f"## {para['paragraph_id']} [{sec}]" if sec else f"## {para['paragraph_id']}"
    lines = [header]
    for s in para["sentences"]:
        lines.append(f"[{s['loc']}] {s['quote']}")
    return lines


def _build_skeleton(case: dict, read_sections: list[str], unread_sections: list[dict]) -> dict:
    no_paper = len(case["paragraphs"]) == 0
    answers = []
    for q in case["questions"]:
        qid = q["question_id"]
        if no_paper:
            answers.append({
                "question_id": qid,
                "answer": "",
                "conditions": [],
                "status": "input_error",
                "claims": [],
                "unanswered_parts": ["输入缺少可读原文"],
            })
        elif not q["question"].strip():
            answers.append({
                "question_id": qid,
                "answer": "",
                "conditions": [],
                "status": "input_error",
                "claims": [],
                "unanswered_parts": ["题干缺失或不可读"],
            })
        else:
            answers.append({
                "question_id": qid,
                "answer": "",
                "conditions": [],
                "status": "answered",
                "claims": [{"text": "", "kind": "reported", "refs": []}],
                "unanswered_parts": [],
            })
    return {
        "source_key": case["source_key"],
        "source_groups": {},
        "answers": answers,
        "coverage": {
            "read_sections": read_sections,
            "unread_sections": unread_sections,
        },
    }


def cmd_inspect(args) -> int:
    case = load_case(args.case)
    state = load_state(args.state, case["source_key"], args.budget_sec)
    total_chars = sum(len(p["text"]) for p in case["paragraphs"])
    sections = list(dict.fromkeys(p["section"] for p in case["paragraphs"] if p["section"]))

    # 1. [META]
    meta = {
        "case_id": case["case_id"],
        "paper_id": case["paper_id"],
        "material_version": case["material_version"],
        "source_key": case["source_key"],
        "paragraph_count": len(case["paragraphs"]),
        "total_chars": total_chars,
        "sections": sections,
        "input_issues": case["issues"],
    }
    if case.get("output_path"):
        meta["output_path"] = case["output_path"]
    if "output_contract" in case:
        meta["output_contract"] = case["output_contract"]
    print("[META] " + json_text(meta))
    task_val = case.get("task")
    if isinstance(task_val, str) and task_val.strip():
        print("[TASK] " + task_val)
    elif isinstance(task_val, dict):
        task_str = next(
            (
                v for k in ("instructions", "instruction", "description", "prompt", "text")
                if isinstance((v := task_val.get(k)), str) and v.strip()
            ),
            "",
        )
        if task_str:
            print("[TASK] " + task_str)

    # 2. [QUESTIONS & SUBPARTS]
    print("\n[QUESTIONS & SUBPARTS]")
    for q in case["questions"]:
        qid = q["question_id"]
        qtxt = q["question"]
        print(f"- {qid}: {qtxt if qtxt else '<UNREADABLE QUESTION>'}")
        explicit_parts = next(
            (q[k] for k in ("parts", "subparts", "subquestions", "sub_questions", "subitems") if q.get(k)),
            None,
        )
        if isinstance(explicit_parts, list) and explicit_parts:
            for idx, part in enumerate(explicit_parts):
                lbl = chr(ord("a") + idx) if idx < 26 else str(idx + 1)
                print(f"    {lbl}. {part}")
        else:
            subs = split_subquestions(qtxt)
            if len(subs) >= 2:
                for idx, part in enumerate(subs):
                    lbl = chr(ord("a") + idx) if idx < 26 else str(idx + 1)
                    print(f"    {lbl}. {part}")

    # 3. [EVIDENCE MAP]
    ev_map = rank_evidence_for_questions(case, top_k=8)
    print("\n[EVIDENCE MAP]")
    for q in case["questions"]:
        qid_str = str(q["question_id"])
        ranked = ev_map.get(qid_str, [])
        if not ranked:
            print(f"- {qid_str}: NONE")
            continue
        summary = " | ".join(
            f"{r['paragraph_id']}({r['score']},{r['section']}:{','.join(r['cues'])})"
            for r in ranked
        )
        print(f"- {qid_str}: {summary}")

    # 4. [WATCHLIST]
    wl = analyze_watchlist(case)
    state["table_note_links"] = wl["table_note_links"]
    state["watchlist_conflicts"] = [
        [c["p1"], c["p2"], f"{c['v1']} vs {c['v2']}"] for c in wl["conflict_pairs"]
    ]
    print("\n[WATCHLIST]")
    if wl["table_note_links"]:
        links_str = "; ".join(f"{k}->[{','.join(v)}]" for k, v in wl["table_note_links"].items())
        print(f"- TABLE_NOTE_LINKS: {links_str}")
    else:
        print("- TABLE_NOTE_LINKS: NONE")

    if wl["errata_hits"]:
        err_str = "; ".join(
            f"{h['paragraph_id']}[{h['section']}]({','.join(h['cues'])})"
            for h in wl["errata_hits"]
        )
        print(f"- ERRATA_CORRECTIONS: {err_str}")
    else:
        print("- ERRATA_CORRECTIONS: NONE")

    if wl["limitations_hits"]:
        lim_str = "; ".join(
            f"{h['paragraph_id']}({','.join(h['cues'])})"
            for h in wl["limitations_hits"][:12]
        )
        print(f"- LIMITATIONS_UNMEASURED: {lim_str}")
    else:
        print("- LIMITATIONS_UNMEASURED: NONE")

    if wl["conflict_pairs"] or wl["explicit_discrepancies"]:
        parts = [
            f"{c['loc1']}({c['v1']}) vs {c['loc2']}({c['v2']}) [{','.join(c['shared'][:3])}]"
            for c in wl["conflict_pairs"]
        ]
        parts.extend(
            f"{d['paragraph_id']}[explicit:{','.join(d['cues'])}]"
            for d in wl["explicit_discrepancies"][:4]
        )
        print("- POTENTIAL_CONFLICTS: " + " | ".join(parts[:8]))
    else:
        print("- POTENTIAL_CONFLICTS: NONE")

    # 5. [FULL PAPER] or [TARGETED PAPER + SECTION INDEX]
    printed_pids: list[str] = []
    if total_chars <= args.max_chars:
        mode = "full"
        print("\n[FULL PAPER]")
        if not case["paragraphs"]:
            print("(No readable numbered paragraphs available in this case; inspect input_issues.)")
        for p in case["paragraphs"]:
            for line in _format_paragraph_block(p):
                print(line)
            printed_pids.append(str(p["paragraph_id"]))
    else:
        mode = "targeted"
        priority_pids: set[str] = set()
        # Abstract / opening paragraphs
        for idx, p in enumerate(case["paragraphs"]):
            if idx < 2 or "abstract" in p["section"].lower():
                priority_pids.add(str(p["paragraph_id"]))
        # Top evidence map hits per question
        for ranked in ev_map.values():
            for r in ranked[:4]:
                priority_pids.add(r["paragraph_id"])
        # All watchlist paragraphs (errata, table notes, linked tables, conflicts)
        for t, notes in wl["table_note_links"].items():
            priority_pids.add(t)
            priority_pids.update(notes)
        priority_pids.update(wl["errata_pids"])
        for c in wl["conflict_pairs"]:
            priority_pids.add(c["p1"])
            priority_pids.add(c["p2"])
        for d in wl["explicit_discrepancies"]:
            priority_pids.add(d["paragraph_id"])
        for h in wl["limitations_hits"][:6]:
            priority_pids.add(h["paragraph_id"])

        used_chars = 0
        selected_indices = []
        for idx, p in enumerate(case["paragraphs"]):
            pid_str = str(p["paragraph_id"])
            if pid_str in priority_pids:
                plen = len(p["text"])
                if selected_indices and used_chars + plen > args.max_chars:
                    continue
                selected_indices.append(idx)
                used_chars += plen

        selected_set = set(selected_indices)
        print(f"\n[TARGETED PAPER] (showing {len(selected_indices)}/{len(case['paragraphs'])} paragraphs, {used_chars}/{total_chars} chars)")
        for idx in selected_indices:
            p = case["paragraphs"][idx]
            for line in _format_paragraph_block(p):
                print(line)
            printed_pids.append(str(p["paragraph_id"]))

        print("\n[SECTION INDEX — UNREAD]")
        unread_by_sec: dict[str, list[dict]] = {}
        for idx, p in enumerate(case["paragraphs"]):
            if idx in selected_set:
                continue
            sec_name = p["section"] or "(unsectioned)"
            unread_by_sec.setdefault(sec_name, []).append(p)
        for sec_name, plist in unread_by_sec.items():
            pids_preview = ",".join(str(x["paragraph_id"]) for x in plist[:8])
            if len(plist) > 8:
                pids_preview += f",...(+{len(plist) - 8})"
            schars = sum(len(x["text"]) for x in plist)
            if sec_name == "(unsectioned)":
                read_hint = f'read --case "{args.case}" --pid "{",".join(str(x["paragraph_id"]) for x in plist[:8])}"'
            else:
                read_hint = f'read --case "{args.case}" --section "{sec_name}"'
            print(f"- {sec_name}: {len(plist)} unread ({pids_preview}, {schars} chars) -> {read_hint}")

    if case.get("unlabelled_extras"):
        print(
            f"\n[UNLABELLED EXTRAS] {len(case['unlabelled_extras'])} unlabelled collection entry(ies) "
            f"recorded in input_issues (do NOT fabricate paragraph_ids for them)."
        )

    merge_read_tracking(state, case, printed_pids)
    state["inspect_mode"] = mode
    save_state(args.state, state)

    # 6. Draft skeleton & optional per-question staging directory
    draft_info = "skipped"
    if not args.no_skeleton and args.draft is not None:
        if args.draft.resolve() == args.case.resolve():
            raise ValueError("--draft must be separate from --case")
        _, unread_cov = _summarize_section_coverage(case, set(state["read_paragraphs"]))
        if not case["paragraphs"] and not unread_cov:
            unread_cov = [{"section": "论文原文", "reason": "输入缺少可读原文"}]
        skeleton = _build_skeleton(case, state["read_sections"], unread_cov)
        atomic_write_json(args.draft, skeleton)
        draft_info = str(args.draft)

    parts_info = ""
    if getattr(args, "parts", None) is not None:
        parts_dir = args.parts
        if parts_dir.resolve() == args.case.resolve().parent and parts_dir.resolve() == Path("/input"):
            raise ValueError("--parts must be a writable temporary directory")
        parts_dir.mkdir(parents=True, exist_ok=True)
        for stale in parts_dir.glob("*.json"):
            try:
                stale.unlink()
            except OSError:
                pass
        parts_info = f" | parts={parts_dir}"

    print(
        "\n" + format_clock(
            state,
            f"mode={mode} | read_paragraphs={len(state['read_paragraphs'])}/{len(case['paragraphs'])} "
            f"| draft={draft_info}{parts_info}",
        )
    )
    return 0


def cmd_read(args) -> int:
    case = load_case(args.case)
    state = load_state(args.state, case["source_key"], args.budget_sec)
    paragraphs = case["paragraphs"]

    # Normalize requested filters
    req_sections = [s.strip() for s in (args.section or []) if s.strip()]
    req_pids = []
    for raw_p in (args.pid or []):
        for piece in raw_p.split(","):
            if piece.strip():
                req_pids.append(piece.strip())
    req_terms = [t.strip() for t in (args.find or []) if t.strip()]

    has_filter = bool(req_sections or req_pids or req_terms)
    selected_idx: set[int] = set()

    if not has_filter:
        selected_idx = set(range(len(paragraphs)))
    else:
        if req_sections:
            sec_exact = {s.casefold() for s in req_sections}
            exact_hits = {
                i for i, p in enumerate(paragraphs)
                if p["section"].casefold() in sec_exact
            }
            if exact_hits:
                selected_idx.update(exact_hits)
            else:
                # Fallback: case-insensitive substring match on section heading.
                for i, p in enumerate(paragraphs):
                    sec_low = p["section"].casefold()
                    if any(s.casefold() in sec_low for s in req_sections):
                        selected_idx.add(i)

        if req_pids:
            pid_cf = {x.casefold() for x in req_pids}
            for i, p in enumerate(paragraphs):
                if str(p["paragraph_id"]).casefold() in pid_cf:
                    selected_idx.add(i)

        if req_terms:
            term_hits = set()
            for i, p in enumerate(paragraphs):
                hay = f"{p['paragraph_id']} {p['section']} {p['text']}".casefold()
                if any(t.casefold() in hay for t in req_terms):
                    term_hits.add(i)
            # Add +/-1 same-section neighbor context for --find matches.
            for i in tuple(term_hits):
                for j in (i - 1, i + 1):
                    if 0 <= j < len(paragraphs) and paragraphs[j]["section"] == paragraphs[i]["section"]:
                        term_hits.add(j)
            selected_idx.update(term_hits)

    ordered = [paragraphs[i] for i in sorted(selected_idx)]
    # Paginate cleanly by --max-chars
    pages: list[list[dict]] = []
    cur_page: list[dict] = []
    used = 0
    for p in ordered:
        plen = len(p["text"]) + len(p["section"]) + 24
        if cur_page and used + plen > args.max_chars:
            pages.append(cur_page)
            cur_page, used = [], 0
        cur_page.append(p)
        used += plen
    if cur_page or not pages:
        pages.append(cur_page)

    if not 1 <= args.page <= len(pages):
        raise ValueError(f"page must be 1..{len(pages)} for the selected text")

    page_items = pages[args.page - 1]
    flt = {"section": req_sections, "pid": req_pids, "find": req_terms}
    print(
        f"[READ] page={args.page}/{len(pages)} showing={len(page_items)} "
        f"matched={len(ordered)}/{len(paragraphs)} filter={json_text(flt)}"
    )
    printed_pids = []
    for p in page_items:
        for line in _format_paragraph_block(p):
            print(line)
        printed_pids.append(str(p["paragraph_id"]))
    if not page_items:
        if paragraphs:
            print("No matching paragraphs found. Review unread sections before concluding absence.")
        else:
            print("No readable numbered paragraphs in this case.")

    merge_read_tracking(state, case, printed_pids)
    save_state(args.state, state)
    all_secs = list(dict.fromkeys(p["section"] for p in paragraphs if p["section"]))
    print(
        format_clock(
            state,
            f"read_sections={len(state['read_sections'])}/{len(all_secs)} "
            f"| read_paragraphs={len(state['read_paragraphs'])}/{len(paragraphs)}",
        )
    )
    return 0


def _load_parts_draft(parts_dir: Path, case: dict, state: dict) -> dict:
    """Merge per-question JSON staging files in parts_dir into a unified draft dict."""
    if not parts_dir.is_dir():
        raise ValueError(f"--parts directory does not exist: {parts_dir}")
    json_files = sorted(p for p in parts_dir.glob("*.json") if p.is_file())
    if not json_files:
        raise ValueError(f"--parts directory contains no *.json files: {parts_dir}")

    merged_groups: dict = {}
    answers: list = []
    seen_qids: dict[str, str] = {}
    explicit_source_key = None
    explicit_coverage = None

    for jf in json_files:
        obj = read_json(jf)
        if not isinstance(obj, dict):
            raise ValueError(f"{jf.name}: expected JSON object")
        fname_low = jf.name.lower()
        if fname_low in ("source_groups.json", "groups.json"):
            src_g = obj.get("source_groups") if isinstance(obj.get("source_groups"), dict) else obj
            merged_groups.update(src_g)
            continue
        if fname_low == "coverage.json":
            explicit_coverage = obj.get("coverage") if isinstance(obj.get("coverage"), dict) else obj
            continue
        if isinstance(obj.get("source_groups"), dict):
            merged_groups.update(obj["source_groups"])
        if "source_key" in obj and obj["source_key"] is not None:
            explicit_source_key = obj["source_key"]
        if isinstance(obj.get("coverage"), dict):
            explicit_coverage = obj["coverage"]

        if "answers" in obj:
            part_answers = as_list(obj["answers"], f"{jf.name}.answers")
            for item in part_answers:
                if not isinstance(item, dict):
                    raise ValueError(f"{jf.name}.answers item must be an object")
                qid_s = str(item.get("question_id"))
                if qid_s in seen_qids:
                    raise ValueError(f"duplicate question_id {qid_s!r} in {jf.name} (already in {seen_qids[qid_s]})")
                seen_qids[qid_s] = jf.name
                answers.append(item)
        elif "question_id" in obj:
            row = {k: v for k, v in obj.items() if k not in ("source_key", "source_groups", "coverage")}
            qid_s = str(row["question_id"])
            if qid_s in seen_qids:
                raise ValueError(f"duplicate question_id {qid_s!r} in {jf.name} (already in {seen_qids[qid_s]})")
            seen_qids[qid_s] = jf.name
            answers.append(row)
        elif fname_low not in ("meta.json",):
            if not any(k in obj for k in ("source_groups", "coverage", "source_key")):
                raise ValueError(f"{jf.name}: expected 'question_id' or 'answers' field")

    if explicit_coverage is None:
        read_secs, unread_secs = _summarize_section_coverage(case, set(state.get("read_paragraphs", [])))
        if not read_secs:
            read_secs = list(dict.fromkeys(p["section"] for p in case["paragraphs"] if p["section"]))
            unread_secs = []
        explicit_coverage = {"read_sections": read_secs, "unread_sections": unread_secs}

    draft_dict: dict = {
        "source_key": explicit_source_key if explicit_source_key is not None else case["source_key"],
        "answers": answers,
        "coverage": explicit_coverage,
    }
    if merged_groups:
        draft_dict["source_groups"] = merged_groups
    return draft_dict


def cmd_build(args) -> int:
    case = load_case(args.case)
    state = load_state(args.state, case["source_key"], args.budget_sec)

    if args.draft is None and args.parts is None:
        raise ValueError("provide --draft <file> or --parts <dir>")
    if args.draft is not None and args.parts is not None:
        raise ValueError("use either --draft <file> or --parts <dir>, not both")

    protected = {args.case.resolve()}
    if args.draft is not None:
        protected.add(args.draft.resolve())
    if args.out.resolve() in protected:
        raise ValueError("keep --out separate from --case and --draft")
    if args.mirror is not None and args.mirror.resolve() in protected:
        raise ValueError("keep --mirror separate from --case and --draft")
    if args.parts is not None and args.out.resolve().parent == args.parts.resolve():
        raise ValueError("keep --out outside --parts directory")

    if args.parts is not None:
        draft_data = _load_parts_draft(args.parts, case, state)
    else:
        draft_data = read_json(args.draft)
    result, auto_fixes, calc_values_by_q = assemble(case, draft_data, draft=True, state=state)

    def verify_formal(parsed):
        assemble(case, parsed, draft=False)

    atomic_write_json(args.out, result, verify_fn=verify_formal)
    if args.mirror is not None and args.mirror.resolve() != args.out.resolve():
        atomic_write_json(args.mirror, result, verify_fn=verify_formal)

    advisories = audit_result(case, result, calc_values_by_q, state=state)
    claims_total = sum(len(a["claims"]) for a in result["answers"])
    summary = {
        "file": str(args.out),
        "questions": len(result["answers"]),
        "statuses": dict(Counter(a["status"] for a in result["answers"])),
        "claims_total": claims_total,
        "advisories_count": len(advisories),
        "auto_fixes": auto_fixes,
    }
    if args.mirror is not None:
        summary["mirror"] = str(args.mirror)

    print(json_text(summary))
    for fx in auto_fixes:
        print(f"[AUTO-FIX] {fx}")
    if advisories:
        for adv in advisories:
            print(adv)
    else:
        print("[AUDIT] NONE")

    all_secs = list(dict.fromkeys(p["section"] for p in case["paragraphs"] if p["section"]))
    print(
        format_clock(
            state,
            f"read_sections={len(result['coverage']['read_sections'])}/{len(all_secs)} "
            f"| advisories={len(advisories)}",
        )
    )
    return 0


def cmd_check(args) -> int:
    case = load_case(args.case)
    state = load_state(args.state, case["source_key"], args.budget_sec)
    data = read_json(args.result)
    result, _, _ = assemble(case, data, draft=False)
    advisories = audit_result(case, result)
    claims_total = sum(len(a["claims"]) for a in result["answers"])
    summary = {
        "file": str(args.result),
        "questions": len(result["answers"]),
        "statuses": dict(Counter(a["status"] for a in result["answers"])),
        "claims_total": claims_total,
        "advisories_count": len(advisories),
        "checked": [
            "identity", "question_ids", "status_fields",
            "literal_evidence", "numeric_boundaries", "coverage",
        ],
    }
    print(json_text(summary))
    if advisories:
        for adv in advisories:
            print(adv)
    else:
        print("[AUDIT] NONE")
    print(format_clock(state, f"advisories={len(advisories)}"))
    return 0


def cmd_fallback(args) -> int:
    if args.out.resolve() == args.case.resolve():
        raise ValueError("keep --out separate from --case")
    if args.mirror is not None and args.mirror.resolve() == args.case.resolve():
        raise ValueError("keep --mirror separate from --case")

    case_id = "unknown_case"
    paper_id = "unknown_paper"
    material_version = "unknown"
    qids = []
    auto_reason = ""

    try:
        loaded = load_case(args.case)
        case_id = loaded["case_id"]
        paper_id = loaded["paper_id"]
        material_version = loaded["material_version"]
        qids = [q["question_id"] for q in loaded["questions"]]
        if loaded["issues"]:
            auto_reason = "; ".join(loaded["issues"][:3])
    except Exception as exc:
        salvaged = salvage_broken_case(args.case)
        case_id = salvaged["case_id"]
        paper_id = salvaged["paper_id"]
        material_version = salvaged["material_version"]
        qids = salvaged["question_ids"]
        auto_reason = salvaged["error"] or f"{type(exc).__name__}: {exc}"

    if not qids:
        qids = ["Q1"]

    reason = (args.reason or auto_reason or "输入文件缺失、格式损坏或不可读").strip()
    answers = [
        {
            "question_id": qid,
            "answer": f"输入文件读取失败，无法基于原文作答：{reason}",
            "conditions": [],
            "status": "input_error",
            "claims": [],
            "unanswered_parts": [f"输入文件不可读或格式损坏：{reason}"],
        }
        for qid in qids
    ]
    result = {
        "case_id": case_id,
        "paper_id": paper_id,
        "material_version": material_version,
        "answers": answers,
        "coverage": {
            "read_sections": [],
            "unread_sections": [
                {"section": "论文原文", "reason": f"输入文件不可读或格式损坏：{reason}"}
            ],
        },
    }

    atomic_write_json(args.out, result)
    if args.mirror is not None and args.mirror.resolve() != args.out.resolve():
        atomic_write_json(args.mirror, result)

    summary = {
        "file": str(args.out),
        "mode": "fallback",
        "case_id": case_id,
        "paper_id": paper_id,
        "questions": len(answers),
        "statuses": {"input_error": len(answers)},
        "reason": reason,
    }
    if args.mirror is not None:
        summary["mirror"] = str(args.mirror)
    print(json_text(summary))
    return 0


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass

    default_state = default_tmp_path("litqa_state.json")
    default_draft = default_tmp_path("litqa_draft.json")

    parser = argparse.ArgumentParser(description="Reading 04 Literature QA Engine v2.2.0 (stdlib only)")
    sub = parser.add_subparsers(dest="action", required=True)

    p_inspect = sub.add_parser("inspect", help="Single-shot paper dossier, BM25 map, watchlist, and skeleton")
    p_inspect.add_argument("--case", type=Path, default=Path("/input/case.json"))
    p_inspect.add_argument("--draft", type=Path, default=default_draft)
    p_inspect.add_argument("--parts", type=Path, default=None, help="Optional per-question staging directory to initialize/clean")
    p_inspect.add_argument("--state", type=Path, default=default_state)
    p_inspect.add_argument("--budget-sec", type=int, default=900)
    p_inspect.add_argument("--max-chars", type=int, default=32000)
    p_inspect.add_argument("--no-skeleton", action="store_true")

    p_read = sub.add_parser("read", help="On-demand targeted read by section, paragraph_id, or --find")
    p_read.add_argument("--case", type=Path, default=Path("/input/case.json"))
    p_read.add_argument("--section", action="append", default=[])
    p_read.add_argument("--pid", action="append", default=[])
    p_read.add_argument("--find", action="append", default=[])
    p_read.add_argument("--page", type=int, default=1)
    p_read.add_argument("--max-chars", type=int, default=7600)
    p_read.add_argument("--state", type=Path, default=default_state)
    p_read.add_argument("--budget-sec", type=int, default=900)

    p_build = sub.add_parser("build", help="Materialize draft or per-question --parts dir into validated result.json + advisories")
    p_build.add_argument("--case", type=Path, default=Path("/input/case.json"))
    p_build.add_argument("--draft", type=Path, default=None)
    p_build.add_argument("--parts", type=Path, default=None, help="Directory of per-question JSON files (e.g. Q1.json, Q2.json, Q3.json)")
    p_build.add_argument("--out", type=Path, default=Path("/app/output/result.json"))
    p_build.add_argument("--mirror", type=Path, default=None)
    p_build.add_argument("--state", type=Path, default=default_state)
    p_build.add_argument("--budget-sec", type=int, default=900)

    p_check = sub.add_parser("check", help="Strict formal verification + advisories on existing result.json")
    p_check.add_argument("--case", type=Path, default=Path("/input/case.json"))
    p_check.add_argument("--result", type=Path, default=Path("/app/output/result.json"))
    p_check.add_argument("--state", type=Path, default=default_state)
    p_check.add_argument("--budget-sec", type=int, default=900)

    p_fallback = sub.add_parser("fallback", help="Fail-safe input_error result.json for broken/unreadable cases")
    p_fallback.add_argument("--case", type=Path, default=Path("/input/case.json"))
    p_fallback.add_argument("--out", type=Path, default=Path("/app/output/result.json"))
    p_fallback.add_argument("--mirror", type=Path, default=None)
    p_fallback.add_argument("--reason", type=str, default="")

    args = parser.parse_args()
    handlers = {
        "inspect": cmd_inspect,
        "read": cmd_read,
        "build": cmd_build,
        "check": cmd_check,
        "fallback": cmd_fallback,
    }
    try:
        return handlers[args.action](args)
    except BrokenPipeError:
        return 0
    except (OSError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
