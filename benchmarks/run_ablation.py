#!/usr/bin/env python3
"""Deterministic 10-probe adversarial ablation suite for literature-qa v3.0.0.

Tests every core guardrail on controlled synthetic fault injections (not official
hidden Harbor cases). Zero external dependencies; runs in < 2 seconds.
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
