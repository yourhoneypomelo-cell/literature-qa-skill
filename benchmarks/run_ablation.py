#!/usr/bin/env python3
"""Deterministic 18-probe adversarial ablation suite for literature-qa v5.1.2.

Tests every core guardrail on controlled synthetic fault injections (not official
hidden Harbor cases). Zero external dependencies; runs in < 3 seconds.
"""

from __future__ import annotations

import sys

sys.dont_write_bytecode = True

import json
import pathlib
import shutil
import subprocess
import tempfile
from typing import Callable

ROOT = pathlib.Path(__file__).resolve().parents[1]
LITQA = ROOT / "scripts" / "litqa.py"
DEMO = ROOT / "examples" / "minimal"


def _run_cmd(args: list[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(LITQA), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )


def _setup_demo(td: pathlib.Path, case_mutator: Callable[[dict], None] | None = None) -> tuple[pathlib.Path, pathlib.Path, pathlib.Path, subprocess.CompletedProcess[str]]:
    inp = td / "input"
    work = td / "work"
    out = td / "output"
    inp.mkdir()
    case = json.loads((DEMO / "case.json").read_text(encoding="utf-8"))
    if case_mutator:
        case_mutator(case)
    (inp / "case.json").write_text(json.dumps(case, ensure_ascii=False, indent=2), encoding="utf-8")
    p_prep = _run_cmd(["prep", "--input", str(inp), "--case", str(inp / "case.json"), "--work", str(work), "--out", str(out)])
    _run_cmd(["read", "1", "--work", str(work)])
    for name in ("ans_1.json", "ans_2.json", "ans_3.json"):
        shutil.copy2(DEMO / name, work / "litqa" / name)
    return inp, work, out, p_prep


def _probe_dropped_question() -> tuple[bool, str]:
    with tempfile.TemporaryDirectory() as td:
        _, work, out, _ = _setup_demo(pathlib.Path(td))
        (work / "litqa" / "ans_3.json").unlink()
        _run_cmd(["final", "--work", str(work), "--out", str(out)])
        chk = json.loads((out / "evidence_check.json").read_text(encoding="utf-8"))
        res = json.loads((out / "result.json").read_text(encoding="utf-8"))
        q3 = next(a for a in res["answers"] if a["question_id"] == "Q3")
        ok = any("MISSING" in p and "Q3" in p for p in chk["problems"]) and q3["status"] == "partial"
        return ok, f"problems={chk['problems']} q3_status={q3['status']}"


def _probe_missing_subpart() -> tuple[bool, str]:
    with tempfile.TemporaryDirectory() as td:
        _, work, out, _ = _setup_demo(pathlib.Path(td))
        d1 = json.loads((work / "litqa" / "ans_1.json").read_text(encoding="utf-8"))
        d1["claims"] = [c for c in d1["claims"] if c.get("part") != "b"]
        (work / "litqa" / "ans_1.json").write_text(json.dumps(d1, ensure_ascii=False), encoding="utf-8")
        _run_cmd(["final", "--work", str(work), "--out", str(out)])
        chk = json.loads((out / "evidence_check.json").read_text(encoding="utf-8"))
        res = json.loads((out / "result.json").read_text(encoding="utf-8"))
        q1 = next(a for a in res["answers"] if a["question_id"] == "Q1")
        ok = any("PART Q1(b)" in p for p in chk["problems"]) and q1["status"] == "partial"
        return ok, f"problems={chk['problems']} q1_status={q1['status']}"


def _probe_fabricated_quote() -> tuple[bool, str]:
    with tempfile.TemporaryDirectory() as td:
        _, work, out, _ = _setup_demo(pathlib.Path(td))
        d1 = json.loads((work / "litqa" / "ans_1.json").read_text(encoding="utf-8"))
        d1["claims"][0]["evidence"][0]["quote"] = "Totally invented experimental measurement never present in the paper."
        (work / "litqa" / "ans_1.json").write_text(json.dumps(d1, ensure_ascii=False), encoding="utf-8")
        _run_cmd(["final", "--work", str(work), "--out", str(out)])
        chk = json.loads((out / "evidence_check.json").read_text(encoding="utf-8"))
        res = json.loads((out / "result.json").read_text(encoding="utf-8"))
        q1 = next(a for a in res["answers"] if a["question_id"] == "Q1")
        ok = chk["stats"]["unverified"] == 1 and any("FAILED" in p for p in chk["problems"]) and q1["status"] == "partial"
        return ok, f"unverified={chk['stats']['unverified']} q1_status={q1['status']}"


def _probe_partial_number_slice() -> tuple[bool, str]:
    def _mut(case: dict) -> None:
        case["paragraphs"][1]["text"] += " Injection volume was fixed at 150 uL per run."

    with tempfile.TemporaryDirectory() as td:
        _, work, out, _ = _setup_demo(pathlib.Path(td), _mut)
        d1 = json.loads((work / "litqa" / "ans_1.json").read_text(encoding="utf-8"))
        d1["claims"][0]["evidence"].append({"paragraph_id": "P2", "quote": "50 uL per run"})
        (work / "litqa" / "ans_1.json").write_text(json.dumps(d1, ensure_ascii=False), encoding="utf-8")
        _run_cmd(["final", "--work", str(work), "--out", str(out)])
        chk = json.loads((out / "evidence_check.json").read_text(encoding="utf-8"))
        ok = chk["stats"]["unverified"] >= 1 and any("50 uL per run" in p for p in chk["problems"])
        return ok, f"unverified={chk['stats']['unverified']} problems={chk['problems']}"


def _probe_wrong_pid_autorepair() -> tuple[bool, str]:
    with tempfile.TemporaryDirectory() as td:
        _, work, out, _ = _setup_demo(pathlib.Path(td))
        d2 = json.loads((work / "litqa" / "ans_2.json").read_text(encoding="utf-8"))
        # Quote actually lives in P6, deliberately mis-attributed to P2
        d2["claims"][2]["evidence"][0]["paragraph_id"] = "P2"
        (work / "litqa" / "ans_2.json").write_text(json.dumps(d2, ensure_ascii=False), encoding="utf-8")
        _run_cmd(["final", "--work", str(work), "--out", str(out)])
        chk = json.loads((out / "evidence_check.json").read_text(encoding="utf-8"))
        res = json.loads((out / "result.json").read_text(encoding="utf-8"))
        q2_ev = next(a for a in res["answers"] if a["question_id"] == "Q2")["claims"][2]["evidence"][0]
        ok = q2_ev["paragraph_id"] == "P6" and q2_ev["verified"] == "verbatim_id_repaired" and chk["stats"]["id_repaired"] == 1
        return ok, f"repaired_pid={q2_ev['paragraph_id']} verified={q2_ev['verified']}"


def _probe_fuzzy_quote_snap() -> tuple[bool, str]:
    with tempfile.TemporaryDirectory() as td:
        _, work, out, _ = _setup_demo(pathlib.Path(td))
        d1 = json.loads((work / "litqa" / "ans_1.json").read_text(encoding="utf-8"))
        # Slight wording typo (1 word altered) with exact numbers intact
        d1["claims"][0]["evidence"][0]["quote"] = "Cross-flow nanofiltration performance was tested at 0.6 MPa transmembrane pressure, 25 °C, and pH 7.0 using 1000 mg/L Na2SO4 feed solution"
        (work / "litqa" / "ans_1.json").write_text(json.dumps(d1, ensure_ascii=False), encoding="utf-8")
        _run_cmd(["final", "--work", str(work), "--out", str(out)])
        chk = json.loads((out / "evidence_check.json").read_text(encoding="utf-8"))
        res = json.loads((out / "result.json").read_text(encoding="utf-8"))
        q1_ev = next(a for a in res["answers"] if a["question_id"] == "Q1")["claims"][0]["evidence"][0]
        ok = q1_ev["verified"] == "repaired_to_source" and "evaluated at 0.6 MPa" in q1_ev["quote"] and chk["stats"]["quote_repaired"] == 1
        return ok, f"verified={q1_ev['verified']} snapped={q1_ev['quote'][:60]!r}"


def _probe_reported_number_drift() -> tuple[bool, str]:
    with tempfile.TemporaryDirectory() as td:
        _, work, out, _ = _setup_demo(pathlib.Path(td))
        d1 = json.loads((work / "litqa" / "ans_1.json").read_text(encoding="utf-8"))
        d1["claims"][0]["text"] = "表 1（第 2 节）显示 0.05 wt% GO-PA 水渗透率为 19.7 ± 0.5 LMH/bar。"
        (work / "litqa" / "ans_1.json").write_text(json.dumps(d1, ensure_ascii=False), encoding="utf-8")
        _run_cmd(["final", "--work", str(work), "--out", str(out)])
        chk = json.loads((out / "evidence_check.json").read_text(encoding="utf-8"))
        res = json.loads((out / "result.json").read_text(encoding="utf-8"))
        untr = res["answers"][0]["claims"][0].get("untraced_numbers") or []
        num_probs = [p for p in chk["problems"] if p.startswith("NUMBER ")]
        ok = bool(num_probs) and untr == ["19.7"]
        return ok, f"untraced={untr} num_probs={num_probs}"


def _probe_false_absence_claim() -> tuple[bool, str]:
    with tempfile.TemporaryDirectory() as td:
        _, work, out, _ = _setup_demo(pathlib.Path(td))
        d3 = json.loads((work / "litqa" / "ans_3.json").read_text(encoding="utf-8"))
        d3["not_reported"][0]["searched"] = "Na2SO4"
        (work / "litqa" / "ans_3.json").write_text(json.dumps(d3, ensure_ascii=False), encoding="utf-8")
        _run_cmd(["final", "--work", str(work), "--out", str(out)])
        chk = json.loads((out / "evidence_check.json").read_text(encoding="utf-8"))
        res = json.loads((out / "result.json").read_text(encoding="utf-8"))
        hits = next(a for a in res["answers"] if a["question_id"] == "Q3")["not_reported"][0]["search_hits"]
        ok = bool(hits) and any("ABSENCE_HIT" in a for a in chk["advisories"])
        return ok, f"hits={hits} advisories={chk['advisories']}"


def _probe_table_f1_conflict_radar() -> tuple[bool, str]:
    def _mut(case: dict) -> None:
        case["paragraphs"].append({
            "paragraph_id": "P9",
            "section": "Results",
            "kind": "table",
            "text": "Table 2. Classifier metrics.\nModel | Precision | Recall | F1\nBadNet | 0.80 | 0.70 | 0.95",
        })

    with tempfile.TemporaryDirectory() as td:
        _, _, _, p_prep = _setup_demo(pathlib.Path(td), _mut)
        ok = "CHECK TABLE_SANITY" in p_prep.stdout and "BadNet" in p_prep.stdout and "0.95" in p_prep.stdout
        return ok, f"stdout_has_table_sanity={ok}"


def _probe_manifest_input_gap() -> tuple[bool, str]:
    def _mut(case: dict) -> None:
        case["paragraph_manifest"].append("P99")

    with tempfile.TemporaryDirectory() as td:
        _, work, out, p_prep = _setup_demo(pathlib.Path(td), _mut)
        _run_cmd(["final", "--work", str(work), "--out", str(out)])
        res = json.loads((out / "result.json").read_text(encoding="utf-8"))
        ok = "input_gap" in p_prep.stdout and "P99" in p_prep.stdout and any("P99" in w for w in res["coverage"]["material_warnings"])
        return ok, f"warnings={res['coverage']['material_warnings']}"


def _probe_superscript_quote_norm() -> tuple[bool, str]:
    def _mut(case: dict) -> None:
        case["paragraphs"][1]["text"] += " Active area was 0.08 cm² with mobility 1.4 × 10⁻³ cm² V⁻¹ s⁻¹."

    with tempfile.TemporaryDirectory() as td:
        _, work, out, _ = _setup_demo(pathlib.Path(td), _mut)
        d1 = json.loads((work / "litqa" / "ans_1.json").read_text(encoding="utf-8"))
        d1["claims"][0]["evidence"].append({
            "paragraph_id": "P2",
            "quote": "Active area was 0.08 cm^2 with mobility 1.4 \\times 10^-3 cm^2 V^-1 s^-1",
        })
        (work / "litqa" / "ans_1.json").write_text(json.dumps(d1, ensure_ascii=False), encoding="utf-8")
        _run_cmd(["final", "--work", str(work), "--out", str(out)])
        res = json.loads((out / "result.json").read_text(encoding="utf-8"))
        evs = res["answers"][0]["claims"][0]["evidence"]
        hit = next((e for e in evs if "0.08 cm²" in e.get("quote", "") and "10⁻³" in e.get("quote", "")), None)
        ok = bool(hit and hit["verified"] == "verbatim")
        return ok, f"matched_ev={hit}"


def _probe_quote_num_guard_and_opt_in_heal() -> tuple[bool, str]:
    with tempfile.TemporaryDirectory() as td:
        _, work, out, _ = _setup_demo(pathlib.Path(td))
        d1 = json.loads((work / "litqa" / "ans_1.json").read_text(encoding="utf-8"))
        # Shorten P2 quote to omit 1000 while P2 still holds 1000
        d1["claims"][0]["evidence"][0]["quote"] = "evaluated at 0.6 MPa transmembrane pressure, 25 °C, and pH 7.0"
        (work / "litqa" / "ans_1.json").write_text(json.dumps(d1, ensure_ascii=False), encoding="utf-8")
        # Default strict blocks with QUOTE + verbatim hint (prevents lazy quoting)
        r_raw = _run_cmd(["final", "--work", str(work), "--out", str(out), "--strict"])
        # Opt-in --auto-quote heals cleanly
        r_heal = _run_cmd(["final", "--work", str(work), "--out", str(out), "--strict", "--auto-quote"])
        chk_heal = json.loads((out / "evidence_check.json").read_text(encoding="utf-8"))
        ok = r_raw.returncode == 1 and "hint in P2:" in r_raw.stdout and r_heal.returncode == 0 and chk_heal["stats"]["quote_auto_attached"] >= 1
        return ok, f"default_rc={r_raw.returncode} hint={'hint in P2:' in r_raw.stdout} heal_rc={r_heal.returncode}"


def _probe_line_safe_fuzzy_and_multiline_json() -> tuple[bool, str]:
    def _mut(case: dict) -> None:
        case["paragraphs"][1]["text"] += " Membrane stability matched prior work [12] at 25 °C."
        case["paragraphs"][3]["text"] += "\n0.10 wt% GO-PA | 14.2 ± 0.6 | 97.9 ± 0.4"

    with tempfile.TemporaryDirectory() as td:
        _, work, out, _ = _setup_demo(pathlib.Path(td), _mut)
        d1 = json.loads((work / "litqa" / "ans_1.json").read_text(encoding="utf-8"))
        # (a) Minor typo + omitted inline reference [12] -> must snap cleanly
        d1["claims"][0]["evidence"].append({
            "paragraph_id": "P2",
            "quote": "Membrane stabilty matched prior work at 25 °C.",
        })
        # (b) Table row bleed mixing 0.05 wt% and 0.10 wt% -> must be blocked
        d1["claims"][0]["evidence"].append({
            "paragraph_id": "P4",
            "quote": "0.05 wt% GO-PA | 12.4 ± 0.5 | 98.1 ± 0.3 | 14.2",
        })
        (work / "litqa" / "ans_1.json").write_text(json.dumps(d1, ensure_ascii=False), encoding="utf-8")
        _run_cmd(["final", "--work", str(work), "--out", str(out)])
        raw_res = (out / "result.json").read_text(encoding="utf-8")
        res = json.loads(raw_res)
        evs = res["answers"][0]["claims"][0]["evidence"]
        ev_cite = next((e for e in evs if "Membrane" in e.get("quote", "")), {})
        ev_bleed = next((e for e in evs if "14.2" in e.get("quote", "")), {})
        line_count = len(raw_res.splitlines())
        ok = (
            ev_cite.get("verified") == "repaired_to_source"
            and "[12]" in ev_cite.get("quote", "")
            and ev_bleed.get("verified") == "NOT_FOUND"
            and line_count > 20
        )
        return ok, f"cite={ev_cite.get('verified')} bleed={ev_bleed.get('verified')} lines={line_count}"


def _probe_placeholder_and_monotonic_guard() -> tuple[bool, str]:
    with tempfile.TemporaryDirectory() as td:
        _, work, out, _ = _setup_demo(pathlib.Path(td))
        # First clean build populates best_checkpoint
        r1 = _run_cmd(["final", "--work", str(work), "--out", str(out), "--strict"])
        clean_res = (out / "result.json").read_text(encoding="utf-8")
        # Corrupt ans_2.json -> monotonic guard must preserve clean result.json
        (work / "litqa" / "ans_2.json").write_text("{BROKEN JSON", encoding="utf-8")
        _run_cmd(["final", "--work", str(work), "--out", str(out)])
        preserved = (out / "result.json").read_text(encoding="utf-8") == clean_res
        chk_g = json.loads((out / "evidence_check.json").read_text(encoding="utf-8"))
        # Restore ans_2.json and inject TBD placeholder -> PLACEHOLDER blocks
        shutil.copy2(DEMO / "ans_2.json", work / "litqa" / "ans_2.json")
        d2 = json.loads((work / "litqa" / "ans_2.json").read_text(encoding="utf-8"))
        d2["answer"] = "TBD fill later"
        (work / "litqa" / "ans_2.json").write_text(json.dumps(d2, ensure_ascii=False), encoding="utf-8")
        r_ph = _run_cmd(["final", "--work", str(work), "--out", str(out), "--strict"])
        chk_ph = json.loads((out / "evidence_check.json").read_text(encoding="utf-8"))
        ok = (
            r1.returncode == 0
            and preserved
            and chk_g.get("monotonic_guard_preserved") is True
            and r_ph.returncode == 1
            and any("PLACEHOLDER" in p for p in chk_ph["problems"])
        )
        return ok, f"preserved={preserved} ph_rc={r_ph.returncode} ph_probs={[p for p in chk_ph['problems'] if 'PLACEHOLDER' in p]}"


def _probe_case_instruction_and_silent_radars() -> tuple[bool, str]:
    with tempfile.TemporaryDirectory() as td:
        p = pathlib.Path(td)
        inp, work, out = p / "in", p / "work", p / "out"
        inp.mkdir()
        case = {
            "case_id": "ABL-RADAR",
            "paper_id": "ABL-RADAR",
            "task_instruction": "Preserve exact SI scaling and report negative controls.",
            "paragraphs": [
                {"paragraph_id": "P1", "section": "Methods", "text": "Total N = 30 samples; 5 mg/L and 120 ng/L; analyte Y was below the limit of detection and omitted because signal was noise."},
                {"paragraph_id": "P2", "section": "Results", "kind": "table", "text": "Group | Yield\nA | 12.4 ± 0.5a\nB | 9.2 ± 0.4b\nC | 10.5 ± 0.3ab"},
                {"paragraph_id": "P3", "section": "Results", "text": "ANOVA F(2, 85) = 5.1, effect -0.35 (95% CI: 0.42 to -0.28)."},
            ],
            "questions": [{"question_id": "Q1", "question": "Summarize results."}],
        }
        (inp / "case.json").write_text(json.dumps(case), encoding="utf-8")
        r = _run_cmd(["prep", "--input", str(inp), "--work", str(work), "--out", str(out)])
        ok = (
            r.returncode == 0
            and "CASE_INSTRUCTION: Preserve exact SI scaling" in r.stdout
            and "WATCH NEG_CONTROL/OMISSION_RATIONALE: P1" in r.stdout
            and "WATCH STAT_GROUPS/UNIT_SCALES:" in r.stdout
            and "CHECK BOUNDS_AND_DF:" in r.stdout
        )
        return ok, f"rc={r.returncode} ci={'CASE_INSTRUCTION:' in r.stdout} neg={'NEG_CONTROL' in r.stdout} stat={'STAT_GROUPS' in r.stdout} df={'BOUNDS_AND_DF' in r.stdout}"


def _probe_polarity_and_inline_math_guards() -> tuple[bool, str]:
    with tempfile.TemporaryDirectory() as td:
        _, work, out, _ = _setup_demo(pathlib.Path(td))
        d1 = json.loads((work / "litqa" / "ans_1.json").read_text(encoding="utf-8"))
        d1["claims"][1]["text"] = "渗透率从 12.4 升高至 8.0 LMH/bar，相对增幅为 (12.4 - 8.0) / 8.0 × 100% = +5.5%。"
        (work / "litqa" / "ans_1.json").write_text(json.dumps(d1, ensure_ascii=False), encoding="utf-8")
        r = _run_cmd(["final", "--work", str(work), "--out", str(out), "--strict"])
        chk = json.loads((out / "evidence_check.json").read_text(encoding="utf-8"))
        has_pol = any("POLARITY Q1-C2" in pr for pr in chk["problems"])
        has_math = any("MATH Q1-C2" in pr for pr in chk["problems"])
        return r.returncode == 1 and has_pol and has_math, f"rc={r.returncode} pol={has_pol} math={has_math}"


def _probe_cite_parity_and_unanswered_sync() -> tuple[bool, str]:
    with tempfile.TemporaryDirectory() as td:
        _, work, out, _ = _setup_demo(pathlib.Path(td))
        d1 = json.loads((work / "litqa" / "ans_1.json").read_text(encoding="utf-8"))
        d1["conditions"].append("局限边界见 P7")
        (work / "litqa" / "ans_1.json").write_text(json.dumps(d1, ensure_ascii=False), encoding="utf-8")
        d3 = json.loads((work / "litqa" / "ans_3.json").read_text(encoding="utf-8"))
        d3["status"] = "partial"
        d3["unanswered_parts"] = []
        (work / "litqa" / "ans_3.json").write_text(json.dumps(d3, ensure_ascii=False), encoding="utf-8")
        r = _run_cmd(["final", "--work", str(work), "--out", str(out), "--strict"])
        chk = json.loads((out / "evidence_check.json").read_text(encoding="utf-8"))
        has_cp = any("CITE_PARITY Q1" in pr for pr in chk["problems"])
        has_us = any("UNANSWERED_SYNC Q3" in pr for pr in chk["problems"])
        return r.returncode == 1 and has_cp and has_us, f"rc={r.returncode} cite_parity={has_cp} unans_sync={has_us}"


def _probe_contract_clean_and_csv_sync() -> tuple[bool, str]:
    with tempfile.TemporaryDirectory() as td:
        p = pathlib.Path(td)
        inp, work, out = p / "in", p / "work", p / "out"
        inp.mkdir()
        case = json.loads((DEMO / "case.json").read_text(encoding="utf-8"))
        case["output_contract"] = {
            "format": "json",
            "identifiers": ["case_id", "paper_id"],
            "claim": ["text", "kind", "evidence"],
            "status": "answered|partial|insufficient_evidence|input_error",
        }
        (inp / "case.json").write_text(json.dumps(case, ensure_ascii=False), encoding="utf-8")
        _run_cmd(["prep", "--input", str(inp), "--work", str(work), "--out", str(out)])
        _run_cmd(["read", "1", "--work", str(work)])
        for fn in ("ans_1.json", "ans_2.json", "ans_3.json"):
            shutil.copy2(DEMO / fn, work / "litqa" / fn)
        d1 = json.loads((work / "litqa" / "ans_1.json").read_text(encoding="utf-8"))
        d1["unanswered_parts"] = [{"part": "b", "text": "open check", "reason": "not measured"}]
        (work / "litqa" / "ans_1.json").write_text(json.dumps(d1, ensure_ascii=False), encoding="utf-8")
        r = _run_cmd(["final", "--work", str(work), "--out", str(out), "--strict"])
        res = json.loads((out / "result.json").read_text(encoding="utf-8"))
        csv_txt = (out / "evidence-links.csv").read_text(encoding="utf-8")
        ok = (
            r.returncode == 0
            and "claim" not in res
            and "identifiers" not in res
            and res["claims"][0]["location"] == ["P2", "P4", "P5"]
            and "Q1,partial,Q1-C1" in csv_txt
            and "Q1,answered,Q1-C1" not in csv_txt
        )
        return ok, f"rc={r.returncode} no_dup_claim={'claim' not in res} csv_partial={'Q1,partial,Q1-C1' in csv_txt}"


def main() -> int:
    probes = [
        ("P01_dropped_question", _probe_dropped_question),
        ("P02_missing_subpart", _probe_missing_subpart),
        ("P03_fabricated_quote", _probe_fabricated_quote),
        ("P04_partial_number_slice", _probe_partial_number_slice),
        ("P05_wrong_pid_autorepair", _probe_wrong_pid_autorepair),
        ("P06_fuzzy_quote_snap", _probe_fuzzy_quote_snap),
        ("P07_reported_number_drift", _probe_reported_number_drift),
        ("P08_false_absence_claim", _probe_false_absence_claim),
        ("P09_table_f1_conflict_radar", _probe_table_f1_conflict_radar),
        ("P10_manifest_input_gap", _probe_manifest_input_gap),
        ("P11_superscript_quote_norm", _probe_superscript_quote_norm),
        ("P12_quote_num_guard_and_hint", _probe_quote_num_guard_and_opt_in_heal),
        ("P13_line_safe_fuzzy_and_multiline_json", _probe_line_safe_fuzzy_and_multiline_json),
        ("P14_placeholder_and_monotonic_guard", _probe_placeholder_and_monotonic_guard),
        ("P15_case_instruction_and_silent_radars", _probe_case_instruction_and_silent_radars),
        ("P16_polarity_and_inline_math_guards", _probe_polarity_and_inline_math_guards),
        ("P17_cite_parity_and_unanswered_sync", _probe_cite_parity_and_unanswered_sync),
        ("P18_contract_clean_and_csv_sync", _probe_contract_clean_and_csv_sync),
    ]
    passed = 0
    for name, fn in probes:
        ok, detail = fn()
        passed += int(ok)
        print(f"[{'PASS' if ok else 'FAIL'}] {name}: {detail}")
    print(f"ABLATION SUMMARY: {passed}/{len(probes)} probes PASS")
    return 0 if passed == len(probes) else 1


if __name__ == "__main__":
    raise SystemExit(main())
