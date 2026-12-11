#!/usr/bin/env python3
"""Comprehensive offline verification & adversarial test suite for literature-qa v2.2.0.

Pure Python 3.12 stdlib unittest. Zero external dependencies, zero network access,
zero leftover temp files or __pycache__ directories. Runnable from anywhere via:
    python3 tests/verify_skill.py
"""

import sys

sys.dont_write_bytecode = True

import contextlib
import io
import json
import os
from pathlib import Path
import subprocess
import tempfile
import time
import unittest


TESTS_DIR = Path(__file__).resolve().parent
SKILL_ROOT = TESTS_DIR.parent
SCRIPTS_DIR = SKILL_ROOT / "scripts"
LITQA_PY = SCRIPTS_DIR / "litqa.py"
EXAMPLES_DIR = SKILL_ROOT / "examples" / "minimal"

if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import caseio  # noqa: E402
import litqa  # noqa: E402


def _write_json(path: Path, obj) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    return path


def _run_cli_inproc(argv: list[str]) -> tuple[int, str, str]:
    """Run litqa.main() in-process with isolated argv and captured stdout/stderr."""
    out_buf = io.StringIO()
    err_buf = io.StringIO()
    old_argv = sys.argv
    try:
        sys.argv = [str(LITQA_PY), *argv]
        with contextlib.redirect_stdout(out_buf), contextlib.redirect_stderr(err_buf):
            try:
                rc = litqa.main()
            except SystemExit as exc:
                rc = exc.code if isinstance(exc.code, int) else 2
    finally:
        sys.argv = old_argv
    return rc, out_buf.getvalue(), err_buf.getvalue()


def _run_cli_subprocess(argv: list[str]) -> subprocess.CompletedProcess:
    """Run scripts/litqa.py as a real subprocess with bytecode disabled and UTF-8 I/O."""
    env = os.environ.copy()
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["PYTHONUTF8"] = "1"
    return subprocess.run(
        [sys.executable, "-B", "-X", "utf8", str(LITQA_PY), *argv],
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=env,
        check=False,
    )


def _base_case() -> dict:
    return {
        "case_id": "unit-case-01",
        "paper_id": "UNIT-2025",
        "material_version": "v1",
        "task": "仅依据给定英文论文回答问题。",
        "paragraphs": [
            {
                "paragraph_id": "P1",
                "section": "Abstract",
                "text": "The Ti-6Al-4V alloy exhibited 94.6% relative density after annealing. See Fig. 1 and Table 1.",
            },
            {
                "paragraph_id": "P2",
                "section": "Methods",
                "text": "We added 150 µL of buffer at 25 ℃ (n = 3). The transit delay was −7.5 ns under “standard” load.",
            },
            {
                "paragraph_id": "P3",
                "section": "Table 1",
                "text": "Table 1: Control achieved 25% efficiency; treated group achieved 15% efficiency; density was 91.4 ± 1.8%.",
            },
            {
                "paragraph_id": "P4",
                "section": "Table 1 Note",
                "text": "*Table 1 Note: All values are mean +/- SD across n = 3 runs; 0.50 MPa and 1,000 mg/L feed.",
            },
            {
                "paragraph_id": "P5",
                "section": "Discussion",
                "text": "This improvement may be due to reduced grain size. High-temperature creep was not measured in this study.",
            },
        ],
        "questions": [
            {
                "question_id": "Q1",
                "question": "实验条件下对照组与处理组效率如何？相对降幅是多少？",
            }
        ],
    }


def _valid_draft_for_base(case_path: Path) -> dict:
    loaded = caseio.load_case(case_path)
    return {
        "source_key": loaded["source_key"],
        "source_groups": {"cond": ["P2:1", "P4:1"]},
        "answers": [
            {
                "question_id": "Q1",
                "answer": "对照组效率为 25%，处理组为 15%，相对降幅为 {{drop}}%。",
                "conditions": ["25 °C，n = 3，0.50 MPa，1000 mg/L"],
                "status": "answered",
                "calc": {
                    "drop": {
                        "op": "drop_pct",
                        "a": {"ref": "P3:1", "literal": "25", "context": "Control achieved 25%"},
                        "b": {"ref": "P3:1", "literal": "15", "context": "treated group achieved 15%"},
                        "places": 1,
                    }
                },
                "claims": [
                    {
                        "text": "标准条件下对照组效率为 25%，处理组效率为 15%（0.50 MPa，1000 mg/L，n = 3）。",
                        "kind": "reported",
                        "refs": ["@cond", "P3:1"],
                    },
                    {
                        "text": "以对照组 25% 为基准，相对降幅为 (25 - 15) / 25 × 100% = {{drop}}%。",
                        "kind": "inferred",
                        "refs": ["P3:1"],
                    },
                ],
                "unanswered_parts": [],
            }
        ],
        "coverage": {
            "read_sections": ["Abstract", "Methods", "Table 1", "Table 1 Note", "Discussion"],
            "unread_sections": [],
        },
    }


# ---------------------------------------------------------------------------
# 1. Universal Schema & Loader (caseio.py)
# ---------------------------------------------------------------------------

class TestUniversalSchemaLoader(unittest.TestCase):
    def test_01_flat_paragraphs_and_sentence_spans(self):
        with tempfile.TemporaryDirectory() as td:
            cpath = _write_json(
                Path(td) / "case.json",
                {
                    "case_id": "c-flat",
                    "paper_id": "p-flat",
                    "material_version": "v1",
                    "paragraphs": [
                        {
                            "paragraph_id": "P1",
                            "section": "Results",
                            "text": (
                                "Table 1. Values of 12.4 +/- 0.5 MPa were reported by Smith et al. in Fig. 2 "
                                "(e.g. 25 C). Second sentence confirms stability."
                            ),
                        }
                    ],
                    "questions": [{"question_id": "Q1", "question": "强度是多少？"}],
                },
            )
            case = caseio.load_case(cpath)
            p1 = case["paragraphs"][0]
            self.assertEqual(len(p1["spans"]), 2)
            for s, e in p1["spans"]:
                self.assertEqual(p1["text"][s:e], p1["sentences"][p1["spans"].index((s, e))]["quote"])
            self.assertIn("Smith et al.", case["loc_refs"]["P1:1"]["quote"])
            self.assertEqual(case["refs"]["R2"]["quote"], "Second sentence confirms stability.")
            self.assertEqual(len(case["source_key"]), 16)

    def test_02_nested_sections_and_subsections(self):
        with tempfile.TemporaryDirectory() as td:
            cpath = _write_json(
                Path(td) / "nested.json",
                {
                    "case_id": "c-nest",
                    "paper_id": "p-nest",
                    "material_version": "v2",
                    "sections": [
                        {
                            "title": "Results",
                            "subsections": [
                                {
                                    "heading": "3.1 Tensile",
                                    "paragraphs": [{"paragraph_id": "P1", "text": "UTS reached 950 MPa."}],
                                }
                            ],
                        },
                        {
                            "section": "Discussion",
                            "paragraphs": {"P2": "Grain refinement improved yield strength."},
                        },
                    ],
                    "questions": [{"question_id": "Q1", "question": "UTS?"}],
                },
            )
            case = caseio.load_case(cpath)
            self.assertEqual([p["paragraph_id"] for p in case["paragraphs"]], ["P1", "P2"])
            self.assertEqual(case["paragraphs"][0]["section"], "3.1 Tensile")
            self.assertEqual(case["paragraphs"][1]["section"], "Discussion")

    def test_03_dict_keyed_paragraphs_and_printed_labels(self):
        with tempfile.TemporaryDirectory() as td:
            c1 = _write_json(
                Path(td) / "dict_p.json",
                {
                    "case_id": "c-dict",
                    "paper_id": "p-dict",
                    "material_version": "v1",
                    "paragraphs": {"P1": "First paragraph.", "P2": {"section": "Methods", "text": "Second paragraph."}},
                    "questions": {"Q1": "Question one?"},
                },
            )
            loaded1 = caseio.load_case(c1)
            self.assertEqual([p["paragraph_id"] for p in loaded1["paragraphs"]], ["P1", "P2"])
            self.assertEqual(loaded1["questions"][0]["question_id"], "Q1")

            c2 = _write_json(
                Path(td) / "printed.json",
                {
                    "case_id": "c-lbl",
                    "paper_id": "p-lbl",
                    "material_version": "v1",
                    "sections": {
                        "Intro": "[P1] Printed bracket label.\n[P2] Second printed block.",
                        "Methods": {"P3": "Dict inside sections dict."},
                    },
                    "questions": ["Q1: What happened?"],
                },
            )
            loaded2 = caseio.load_case(c2)
            self.assertEqual([p["paragraph_id"] for p in loaded2["paragraphs"]], ["P1", "P2", "P3"])
            self.assertEqual(loaded2["paragraphs"][0]["text"], "Printed bracket label.")
            self.assertEqual(loaded2["questions"][0]["question_id"], "Q1")

    def test_04_extra_collections_without_duplication(self):
        with tempfile.TemporaryDirectory() as td:
            cpath = _write_json(
                Path(td) / "extras.json",
                {
                    "case_id": "c-ext",
                    "paper_id": "p-ext",
                    "material_version": "v1",
                    "abstract": {"paragraph_id": "P1", "text": "Abstract text verbatim."},
                    "paragraphs": [
                        {"paragraph_id": "P1", "section": "Abstract", "text": "Abstract text verbatim."},
                        {"paragraph_id": "P2", "section": "Results", "text": "Main result 12 MPa."},
                    ],
                    "tables": [{"table_id": "T1", "text": "Table 1: Yield 400 MPa."}],
                    "footnotes": [{"footnote_id": "T1n", "text": "Note: n = 3 replicates."}],
                    "errata": [{"erratum_id": "E1", "text": "Erratum: Table 1 value was misprinted as 400; should read 420 MPa."}],
                    "references": [{"ref_id": "Ref1", "text": "Doe et al., 2024."}],
                    "appendices": ["Unlabelled appendix paragraph without id."],
                    "questions": [{"question_id": "Q1", "question": "Result?"}],
                },
            )
            case = caseio.load_case(cpath)
            pids = [p["paragraph_id"] for p in case["paragraphs"]]
            # P1 must NOT be duplicated; T1, T1n, E1, Ref1 must be kept; unlabelled appendix logged in issues.
            self.assertEqual(pids.count("P1"), 1)
            self.assertEqual(set(pids), {"P1", "P2", "T1", "T1n", "E1", "Ref1"})
            self.assertEqual(len(case["unlabelled_extras"]), 1)
            self.assertTrue(any("unlabelled appendices" in iss for iss in case["issues"]))

    def test_05_integer_ids_and_float_version_preserved(self):
        with tempfile.TemporaryDirectory() as td:
            cpath = _write_json(
                Path(td) / "int_ids.json",
                {
                    "case_id": 404,
                    "paper_id": 2025,
                    "material_version": 1.5,
                    "paragraphs": [
                        {"paragraph_id": 1, "section": "Abstract", "text": "Measured 42 MPa."},
                        {"paragraph_id": 2, "section": "Methods", "text": "Tested at 25 C."},
                    ],
                    "questions": [{"question_id": 101, "question": "强度是多少？"}],
                },
            )
            case = caseio.load_case(cpath)
            self.assertIs(type(case["case_id"]), int)
            self.assertIs(type(case["paper_id"]), int)
            self.assertIs(type(case["material_version"]), float)
            self.assertIs(type(case["paragraphs"][0]["paragraph_id"]), int)
            self.assertIs(type(case["questions"][0]["question_id"]), int)
            self.assertEqual(case["paragraphs"][0]["paragraph_id"], 1)
            self.assertEqual(case["questions"][0]["question_id"], 101)

    def test_06_reject_duplicate_json_keys(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "dup.json"
            p.write_text(
                '{"case_id":"c1","case_id":"c1","paper_id":"p1","material_version":"v1",'
                '"paragraphs":[{"paragraph_id":"P1","text":"x"}],"questions":[{"question_id":"Q1","question":"y"}]}',
                encoding="utf-8",
            )
            with self.assertRaisesRegex(ValueError, "duplicate JSON key"):
                caseio.load_case(p)

    def test_07_reject_nan_and_infinity(self):
        with tempfile.TemporaryDirectory() as td:
            for bad in ("NaN", "Infinity", "-Infinity"):
                p = Path(td) / f"bad_{bad}.json"
                p.write_text(
                    f'{{"case_id":"c1","paper_id":"p1","material_version":{bad},'
                    '"paragraphs":[{"paragraph_id":"P1","text":"x"}],"questions":[{"question_id":"Q1","question":"y"}]}',
                    encoding="utf-8",
                )
                with self.assertRaisesRegex(ValueError, "invalid JSON number"):
                    caseio.load_case(p)

    def test_08_reject_conflicting_ids(self):
        with tempfile.TemporaryDirectory() as td:
            p1 = _write_json(
                Path(td) / "conflict_case.json",
                {
                    "case_id": "c1",
                    "id": "c2",
                    "paper_id": "p1",
                    "material_version": "v1",
                    "paragraphs": [{"paragraph_id": "P1", "text": "x"}],
                    "questions": [{"question_id": "Q1", "question": "y"}],
                },
            )
            with self.assertRaisesRegex(ValueError, "conflicting case_id"):
                caseio.load_case(p1)

            p2 = _write_json(
                Path(td) / "dup_pid.json",
                {
                    "case_id": "c1",
                    "paper_id": "p1",
                    "material_version": "v1",
                    "paragraphs": [
                        {"paragraph_id": "P1", "text": "first"},
                        {"paragraph_id": "P1", "text": "second"},
                    ],
                    "questions": [{"question_id": "Q1", "question": "y"}],
                },
            )
            with self.assertRaisesRegex(ValueError, "duplicate paragraph_id"):
                caseio.load_case(p2)

    def test_09_salvage_broken_case_resilience(self):
        with tempfile.TemporaryDirectory() as td:
            trunc = Path(td) / "truncated.json"
            trunc.write_text(
                '{"case_id": "C-TRUNC", "paper_id": "P-TRUNC", "material_version": 3, '
                '"task": "Write to /app/output/result.json", '
                '"questions": [{"question_id": "Q1", "question": "first"}, {"question_id": 2, "question": "broken',
                encoding="utf-8",
            )
            s1 = caseio.salvage_broken_case(trunc)
            self.assertEqual(s1["case_id"], "C-TRUNC")
            self.assertEqual(s1["paper_id"], "P-TRUNC")
            self.assertEqual(s1["material_version"], 3)
            self.assertEqual(s1["question_ids"], ["Q1", 2])
            self.assertEqual(s1["output_path"], "/app/output/result.json")

            corrupt = Path(td) / "garbage.json"
            corrupt.write_bytes(b"\xff\xfe\x00not-json{{{")
            s2 = caseio.salvage_broken_case(corrupt)
            self.assertEqual(s2["case_id"], "unknown_case")
            self.assertEqual(s2["question_ids"], [])

            missing = Path(td) / "does_not_exist.json"
            s3 = caseio.salvage_broken_case(missing)
            self.assertEqual(s3["case_id"], "unknown_case")
            self.assertTrue(s3["error"])


# ---------------------------------------------------------------------------
# 2. 1-Shot inspect, Evidence Map & Watchlist (litqa.py)
# ---------------------------------------------------------------------------

class TestInspectEvidenceMapAndWatchlist(unittest.TestCase):
    def test_10_inspect_full_mode_and_skeleton(self):
        with tempfile.TemporaryDirectory() as td:
            cpath = _write_json(Path(td) / "case.json", _base_case())
            dpath = Path(td) / "skel.json"
            spath = Path(td) / "state.json"
            rc, out, err = _run_cli_inproc(["inspect", "--case", str(cpath), "--draft", str(dpath), "--state", str(spath)])
            self.assertEqual(rc, 0, err)
            for marker in ("[META]", "[TASK]", "[QUESTIONS & SUBPARTS]", "[EVIDENCE MAP]", "[WATCHLIST]", "[FULL PAPER]", "[CLOCK]"):
                self.assertIn(marker, out)
            self.assertIn("mode=full", out)
            skel = json.loads(dpath.read_text(encoding="utf-8"))
            self.assertEqual(skel["answers"][0]["question_id"], "Q1")
            self.assertEqual(skel["coverage"]["unread_sections"], [])
            state = json.loads(spath.read_text(encoding="utf-8"))
            self.assertEqual(state["inspect_mode"], "full")
            self.assertEqual(len(state["read_paragraphs"]), 5)

    def test_11_inspect_dict_task_does_not_crash(self):
        with tempfile.TemporaryDirectory() as td:
            obj = {
                "case_id": "c-dt",
                "paper_id": "p-dt",
                "material_version": "v1",
                "task": {
                    "instructions": "Answer based strictly on the paper.",
                    "questions": [{"question_id": "Q1", "question": "What is reported?"}],
                },
                "paragraphs": [{"paragraph_id": "P1", "section": "Results", "text": "Value is 10 MPa."}],
            }
            cpath = _write_json(Path(td) / "case.json", obj)
            rc, out, err = _run_cli_inproc(["inspect", "--case", str(cpath), "--no-skeleton", "--state", str(Path(td) / "s.json")])
            self.assertEqual(rc, 0, err)
            self.assertIn("[TASK] Answer based strictly on the paper.", out)

    def test_12_inspect_targeted_mode_and_truthful_read_tracking(self):
        with tempfile.TemporaryDirectory() as td:
            filler = " Detailed experimental protocol background prose." * 12
            obj = {
                "case_id": "c-tgt",
                "paper_id": "p-tgt",
                "material_version": "v1",
                "paragraphs": [
                    {"paragraph_id": "P1", "section": "Abstract", "text": "Summary of catalytic testing." + filler},
                    {"paragraph_id": "P2", "section": "Methods", "text": "Catalyst loading 0.5 g/L." + filler},
                    {"paragraph_id": "P3", "section": "Results", "text": "Degradation reached 92%." + filler},
                    {"paragraph_id": "P4", "section": "Results", "text": "Kinetic constant k = 0.045 min^-1." + filler},
                    {"paragraph_id": "P5", "section": "Discussion", "text": "Long discussion about mechanism." + filler},
                    {"paragraph_id": "P6", "section": "Appendix", "text": "Supplementary synthesis details." + filler},
                ],
                "questions": [{"question_id": "Q1", "question": "降解效率是多少？"}],
            }
            cpath = _write_json(Path(td) / "long.json", obj)
            dpath = Path(td) / "skel.json"
            spath = Path(td) / "state.json"
            rc, out, err = _run_cli_inproc(
                ["inspect", "--case", str(cpath), "--draft", str(dpath), "--state", str(spath), "--max-chars", "1300"]
            )
            self.assertEqual(rc, 0, err)
            self.assertIn("mode=targeted", out)
            self.assertIn("[TARGETED PAPER]", out)
            self.assertIn("[SECTION INDEX — UNREAD]", out)
            state1 = json.loads(spath.read_text(encoding="utf-8"))
            self.assertEqual(state1["inspect_mode"], "targeted")
            self.assertNotIn("Appendix", state1["read_sections"])

            # Now read Appendix via read --section and verify state truthfully updates.
            rc2, out2, err2 = _run_cli_inproc(
                ["read", "--case", str(cpath), "--section", "Appendix", "--state", str(spath)]
            )
            self.assertEqual(rc2, 0, err2)
            self.assertIn("## P6 [Appendix]", out2)
            state2 = json.loads(spath.read_text(encoding="utf-8"))
            self.assertIn("Appendix", state2["read_sections"])
            self.assertIn("P6", state2["read_paragraphs"])

    def test_13_read_filters_pid_find_and_pagination(self):
        with tempfile.TemporaryDirectory() as td:
            cpath = _write_json(Path(td) / "case.json", _base_case())
            spath = Path(td) / "state.json"
            rc1, out1, _ = _run_cli_inproc(["read", "--case", str(cpath), "--pid", "P2,P4", "--state", str(spath)])
            self.assertEqual(rc1, 0)
            self.assertIn("## P2 [Methods]", out1)
            self.assertIn("## P4 [Table 1 Note]", out1)
            self.assertNotIn("## P5 [Discussion]", out1)

            rc2, out2, _ = _run_cli_inproc(["read", "--case", str(cpath), "--find", "nonexistent_xyz", "--state", str(spath)])
            self.assertEqual(rc2, 0)
            self.assertIn("No matching paragraphs found", out2)

            rc3, out3, _ = _run_cli_inproc(["read", "--case", str(cpath), "--max-chars", "150", "--page", "2", "--state", str(spath)])
            self.assertEqual(rc3, 0)
            self.assertIn("page=2/", out3)

    def test_14_bilingual_zh_to_en_stem_retrieval(self):
        with tempfile.TemporaryDirectory() as td:
            cpath = _write_json(
                Path(td) / "stem.json",
                {
                    "case_id": "c-stem",
                    "paper_id": "p-stem",
                    "material_version": "v1",
                    "paragraphs": [
                        {"paragraph_id": "P1", "section": "Materials", "text": "After annealing at 800 C, tensile strength reached 1120 MPa with 14% elongation."},
                        {"paragraph_id": "P2", "section": "Systems", "text": "INT4 quantization reduced KV cache memory footprint and improved decode throughput to 145 tokens/s with lower latency."},
                        {"paragraph_id": "P3", "section": "Catalysis", "text": "After 30 min dark adsorption equilibrium, visible light photocatalytic degradation removed 96% dye with negligible metal leaching."},
                        {"paragraph_id": "P4", "section": "References", "text": "Tensile quantization photocatalytic degradation reference list entry."},
                    ],
                    "questions": [
                        {"question_id": "Q1", "question": "退火处理后合金的抗拉强度和延展率分别是多少？"},
                        {"question_id": "Q2", "question": "量化方法对显存、推理吞吐和延迟有何影响？"},
                        {"question_id": "Q3", "question": "暗吸附平衡后可见光光催化降解效率与金属浸出情况如何？"},
                    ],
                },
            )
            case = caseio.load_case(cpath)
            ranked = litqa.rank_evidence_for_questions(case, top_k=3)
            self.assertEqual(ranked["Q1"][0]["paragraph_id"], "P1")
            self.assertEqual(ranked["Q2"][0]["paragraph_id"], "P2")
            self.assertEqual(ranked["Q3"][0]["paragraph_id"], "P3")

    def test_15_watchlist_table_note_links_precision(self):
        with tempfile.TemporaryDirectory() as td:
            cpath = _write_json(
                Path(td) / "tables.json",
                {
                    "case_id": "c-tbl",
                    "paper_id": "p-tbl",
                    "material_version": "v1",
                    "paragraphs": [
                        {"paragraph_id": "P1", "section": "Table 1", "text": "Table 1: Tensile yield strength 450 MPa."},
                        {"paragraph_id": "P2", "section": "Table 2", "text": "Table 2: Thermal conductivity 4.2 W/mK."},
                        {"paragraph_id": "P3", "section": "Table 2 Note", "text": "Note to Table 2: Measured at 300 K across n = 5 samples."},
                        {"paragraph_id": "P4", "section": "Results", "text": "Summary prose."},
                        {"paragraph_id": "P5", "section": "Erratum", "text": "Erratum: In Table 2, thermal conductivity was misprinted as 4.2 and should read 2.4 W/mK."},
                        {"paragraph_id": "T3", "section": "Results", "text": "Table 3: Electrical resistance 12 Ohm."},
                        {"paragraph_id": "T3n", "section": "Results", "text": "*Table 3 Note: Four-probe geometry."},
                    ],
                    "questions": [{"question_id": "Q1", "question": "Table 2 thermal conductivity?"}],
                },
            )
            wl = litqa.analyze_watchlist(caseio.load_case(cpath))
            self.assertNotIn("P1", wl["table_note_links"])
            self.assertEqual(wl["table_note_links"]["P2"], ["P3", "P5"])
            self.assertEqual(wl["table_note_links"]["T3"], ["T3n"])

    def test_16_watchlist_errata_and_limitations_flags(self):
        with tempfile.TemporaryDirectory() as td:
            cpath = _write_json(
                Path(td) / "wl.json",
                {
                    "case_id": "c-wl",
                    "paper_id": "p-wl",
                    "material_version": "v1",
                    "paragraphs": [
                        {"paragraph_id": "P1", "section": "Results", "text": "Baseline reached 80%."},
                        {"paragraph_id": "P2", "section": "Correction to Table 1", "text": "Post-acceptance erratum: Table 1 was transcribed in error and should read 84%."},
                        {"paragraph_id": "P3", "section": "Limitations", "text": "Long-term stability was not measured and toxicity was not evaluated in this study."},
                    ],
                    "questions": [{"question_id": "Q1", "question": "Check errata and limits."}],
                },
            )
            wl = litqa.analyze_watchlist(caseio.load_case(cpath))
            self.assertIn("P2", wl["errata_pids"])
            lim_pids = [h["paragraph_id"] for h in wl["limitations_hits"]]
            self.assertIn("P3", lim_pids)

    def test_17_watchlist_potential_conflicts_cross_section(self):
        with tempfile.TemporaryDirectory() as td:
            cpath = _write_json(
                Path(td) / "conflict.json",
                {
                    "case_id": "c-conf",
                    "paper_id": "p-conf",
                    "material_version": "v1",
                    "paragraphs": [
                        {
                            "paragraph_id": "P1",
                            "section": "Abstract",
                            "text": "The catalyst achieved 94.6% tetracycline degradation after 60 min under visible light.",
                        },
                        {
                            "paragraph_id": "P2",
                            "section": "Table 1",
                            "text": "Table 1: Tetracycline degradation after 60 min under visible light was 91.4 ± 1.8% (n = 3).",
                        },
                    ],
                    "questions": [{"question_id": "Q1", "question": "降解率是多少？"}],
                },
            )
            wl = litqa.analyze_watchlist(caseio.load_case(cpath))
            self.assertTrue(wl["conflict_pairs"])
            pair = wl["conflict_pairs"][0]
            self.assertEqual({pair["p1"], pair["p2"]}, {"P1", "P2"})
            self.assertIn("94.6", pair["v1"] + pair["v2"])
            self.assertIn("91.4", pair["v1"] + pair["v2"])


# ---------------------------------------------------------------------------
# 3. Verbatim Materialization & Span Slicing
# ---------------------------------------------------------------------------

class TestVerbatimMaterializationAndSpans(unittest.TestCase):
    def test_18_ref_formats_single_span_whole_and_r_compat(self):
        with tempfile.TemporaryDirectory() as td:
            cpath = _write_json(Path(td) / "case.json", _base_case())
            case = caseio.load_case(cpath)
            r_single = litqa.resolve_ref("P2:1", case, "test")
            self.assertEqual(r_single["quote"], "We added 150 µL of buffer at 25 ℃ (n = 3).")
            r_span = litqa.resolve_ref("P2:1-2", case, "test")
            self.assertEqual(r_span["quote"], case["paragraph_by_str"]["P2"]["text"])
            r_whole = litqa.resolve_ref("P2", case, "test")
            self.assertEqual(r_whole["quote"], case["paragraph_by_str"]["P2"]["text"])
            r_compat = litqa.resolve_ref("R3", case, "test")
            self.assertEqual(r_compat["paragraph_id"], "P2")
            self.assertEqual(r_compat["quote"], r_single["quote"])

    def test_19_source_groups_expansion_and_zero_leak(self):
        with tempfile.TemporaryDirectory() as td:
            obj = _base_case()
            obj["questions"].append({"question_id": "Q2", "question": "第二题同样依赖共享条件。"})
            cpath = _write_json(Path(td) / "case.json", obj)
            draft = _valid_draft_for_base(cpath)
            draft["answers"].append({
                "question_id": "Q2",
                "answer": "在相同条件下（25 °C，0.50 MPa，1000 mg/L，n = 3），处理组效率为 15%。",
                "conditions": ["25 °C，n = 3，0.50 MPa，1000 mg/L"],
                "status": "answered",
                "claims": [{"text": "相同条件下处理组为 15%（0.50 MPa，1000 mg/L，n = 3）。", "kind": "reported", "refs": ["@cond", "P3:1"]}],
                "unanswered_parts": [],
            })
            case = caseio.load_case(cpath)
            res, _, _ = litqa.assemble(case, draft, draft=True)
            serialized = json.dumps(res, ensure_ascii=False)
            for forbidden in ("@cond", "source_groups", "source_key", '"refs"', '"calc"'):
                self.assertNotIn(forbidden, serialized)
            # Both Q1 and Q2 must contain expanded P2 and P4 evidence independently.
            for ans in res["answers"]:
                pids = {e["paragraph_id"] for c in ans["claims"] for e in c["evidence"]}
                self.assertTrue({"P2", "P4", "P3"}.issubset(pids))

            # Nested @group must hard-reject.
            bad_draft = json.loads(json.dumps(draft))
            bad_draft["source_groups"]["g2"] = ["@cond"]
            bad_draft["answers"][1]["claims"][0]["refs"] = ["@g2"]
            with self.assertRaisesRegex(ValueError, "nested source group"):
                litqa.assemble(case, bad_draft, draft=True)

    def test_20_mixed_refs_and_evidence_merge_dedup(self):
        with tempfile.TemporaryDirectory() as td:
            cpath = _write_json(Path(td) / "case.json", _base_case())
            case = caseio.load_case(cpath)
            draft = _valid_draft_for_base(cpath)
            p3_sent = case["loc_refs"]["P3:1"]["quote"]
            draft["answers"][0]["claims"][0]["evidence"] = [
                {"paragraph_id": "P3", "quote": p3_sent},  # exact duplicate of P3:1
                {"paragraph_id": "P1", "quote": "94.6% relative density"},  # additional quote
            ]
            res, _, _ = litqa.assemble(case, draft, draft=True)
            ev = res["answers"][0]["claims"][0]["evidence"]
            p3_quotes = [e["quote"] for e in ev if e["paragraph_id"] == "P3"]
            self.assertEqual(len(p3_quotes), 1)
            self.assertTrue(any(e["paragraph_id"] == "P1" and e["quote"] == "94.6% relative density" for e in ev))

    def test_21_unicode_typography_recovery_exact_verbatim(self):
        with tempfile.TemporaryDirectory() as td:
            cpath = _write_json(Path(td) / "case.json", _base_case())
            case = caseio.load_case(cpath)
            draft = _valid_draft_for_base(cpath)
            # Draft uses Greek μ, ASCII °C, ASCII hyphen -, and straight quotes "" instead of source µ, ℃, −, “”.
            draft["answers"][0]["claims"][0]["refs"] = ["P3:1", "P4:1"]
            draft["answers"][0]["claims"][0]["evidence"] = [
                {"paragraph_id": "P2", "quote": 'We added 150 μL of buffer at 25 °C (n = 3).'},
                {"paragraph_id": "P2", "quote": 'delay was -7.5 ns under "standard" load.'},
            ]
            res, _, _ = litqa.assemble(case, draft, draft=True)
            p2_quotes = [e["quote"] for e in res["answers"][0]["claims"][0]["evidence"] if e["paragraph_id"] == "P2"]
            self.assertIn("We added 150 µL of buffer at 25 ℃ (n = 3).", p2_quotes)
            self.assertIn("delay was −7.5 ns under “standard” load.", p2_quotes)
            # Materialized result must pass strict check (draft=False)!
            litqa.assemble(case, res, draft=False)

    def test_22_intact_short_number_coexisting_with_longer_number(self):
        src = "Samples were tested at 5 min and 15 min, with 150 µL and 50 µL buffer."
        self.assertEqual(litqa.verbatim_match(src, "5 min", flexible=False), "5 min")
        self.assertEqual(litqa.verbatim_match(src, "50 µL", flexible=False), "50 µL")

    def test_23_integer_pid_and_qid_full_roundtrip(self):
        with tempfile.TemporaryDirectory() as td:
            cpath = _write_json(
                Path(td) / "int_case.json",
                {
                    "case_id": 7,
                    "paper_id": 88,
                    "material_version": 2,
                    "paragraphs": [
                        {"paragraph_id": 1, "section": "Methods", "text": "Measured at 25 C (n = 3)."},
                        {"paragraph_id": 2, "section": "Results", "text": "Strength was 420 MPa."},
                    ],
                    "questions": [{"question_id": 101, "question": "强度是多少？"}],
                },
            )
            case = caseio.load_case(cpath)
            draft = {
                "source_key": case["source_key"],
                "answers": [
                    {
                        "question_id": 101,
                        "answer": "在 25 °C（n = 3）下，强度为 420 MPa。",
                        "conditions": ["25 °C，n = 3"],
                        "status": "answered",
                        "claims": [
                            {
                                "text": "在 25 °C（n = 3）下强度为 420 MPa。",
                                "kind": "reported",
                                "refs": ["1:1"],
                                "evidence": [{"paragraph_id": "2", "quote": "Strength was 420 MPa."}],
                            }
                        ],
                        "unanswered_parts": [],
                    }
                ],
                "coverage": {"read_sections": ["Methods", "Results"], "unread_sections": []},
            }
            res, fixes, _ = litqa.assemble(case, draft, draft=True)
            self.assertTrue(any("paragraph_id" in f for f in fixes))
            self.assertIs(type(res["answers"][0]["question_id"]), int)
            for e in res["answers"][0]["claims"][0]["evidence"]:
                self.assertIs(type(e["paragraph_id"]), int)
            litqa.assemble(case, res, draft=False)


# ---------------------------------------------------------------------------
# 4. Adversarial Negative Controls (Innovation Proof!)
# ---------------------------------------------------------------------------

class TestAdversarialNegativeControls(unittest.TestCase):
    def test_24_hard_reject_cropped_number_150_to_50(self):
        with tempfile.TemporaryDirectory() as td:
            cpath = _write_json(Path(td) / "case.json", _base_case())
            draft = _valid_draft_for_base(cpath)
            draft["answers"][0]["claims"][0]["evidence"] = [{"paragraph_id": "P2", "quote": "50 µL"}]
            dpath = _write_json(Path(td) / "draft.json", draft)
            rc, _, err = _run_cli_inproc(["build", "--case", str(cpath), "--draft", str(dpath), "--out", str(Path(td) / "out.json")])
            self.assertEqual(rc, 2)
            self.assertIn("cuts through a source number", err)

    def test_25_hard_reject_cropped_minus_sign(self):
        with tempfile.TemporaryDirectory() as td:
            cpath = _write_json(Path(td) / "case.json", _base_case())
            draft = _valid_draft_for_base(cpath)
            draft["answers"][0]["claims"][0]["evidence"] = [{"paragraph_id": "P2", "quote": "7.5 ns"}]
            dpath = _write_json(Path(td) / "draft.json", draft)
            rc, _, err = _run_cli_inproc(["build", "--case", str(cpath), "--draft", str(dpath), "--out", str(Path(td) / "out.json")])
            self.assertEqual(rc, 2)
            self.assertIn("cuts through a source number", err)

    def test_26_hard_reject_wrong_paragraph_and_paraphrased_quote(self):
        with tempfile.TemporaryDirectory() as td:
            cpath = _write_json(Path(td) / "case.json", _base_case())
            case = caseio.load_case(cpath)

            # Wrong paragraph quote
            d1 = _valid_draft_for_base(cpath)
            d1["answers"][0]["claims"][0]["evidence"] = [{"paragraph_id": "P1", "quote": "We added 150 µL of buffer"}]
            with self.assertRaisesRegex(ValueError, "does not occur"):
                litqa.assemble(case, d1, draft=True)

            # Paraphrased quote
            d2 = _valid_draft_for_base(cpath)
            d2["answers"][0]["claims"][0]["evidence"] = [{"paragraph_id": "P2", "quote": "150 µL buffer was added at 25 ℃"}]
            with self.assertRaisesRegex(ValueError, "does not occur"):
                litqa.assemble(case, d2, draft=True)

    def test_27_prior_valid_out_preserved_on_failed_build(self):
        with tempfile.TemporaryDirectory() as td:
            cpath = _write_json(Path(td) / "case.json", _base_case())
            good_draft = _write_json(Path(td) / "good.json", _valid_draft_for_base(cpath))
            out_path = Path(td) / "result.json"
            state_path = Path(td) / "state.json"

            rc_ok, _, err_ok = _run_cli_inproc(
                ["build", "--case", str(cpath), "--draft", str(good_draft), "--out", str(out_path), "--state", str(state_path)]
            )
            self.assertEqual(rc_ok, 0, err_ok)
            before_bytes = out_path.read_bytes()

            bad = _valid_draft_for_base(cpath)
            bad["answers"][0]["claims"][0]["evidence"] = [{"paragraph_id": "P2", "quote": "50 µL"}]
            bad_draft = _write_json(Path(td) / "bad.json", bad)

            p_fail = _run_cli_subprocess(
                ["build", "--case", str(cpath), "--draft", str(bad_draft), "--out", str(out_path), "--state", str(state_path)]
            )
            self.assertEqual(p_fail.returncode, 2)
            self.assertEqual(out_path.read_bytes(), before_bytes)
            self.assertEqual(list(Path(td).glob("*.tmp")), [])

    def test_28_calc_all_10_ops_and_unicode_minus_binding(self):
        with tempfile.TemporaryDirectory() as td:
            cpath = _write_json(Path(td) / "case.json", _base_case())
            case = caseio.load_case(cpath)
            texts = {(type(p["paragraph_id"]), p["paragraph_id"]): p["text"] for p in case["paragraphs"]}
            spec = {
                "d": {"op": "difference", "a": 25, "b": 15, "places": 1},
                "ad": {"op": "abs_diff", "a": 15, "b": 25, "places": 1},
                "s2": {"op": "sum", "a": 10, "b": 5, "places": 0},
                "sl": {"op": "sum", "values": [10, 20, 30], "places": 0},
                "m2": {"op": "mean", "a": 10, "b": 20, "places": 1},
                "ml": {"op": "mean", "values": [10, 20, 30], "places": 1},
                "pr": {"op": "product", "a": 4, "b": 2.5, "places": 1},
                "rt": {"op": "ratio", "a": 15, "b": 25, "places": 2},
                "pc": {"op": "percent", "a": 15, "b": 25, "places": 1},
                "dp": {"op": "drop_pct", "a": 25, "b": 15, "places": 1},
                "cp": {"op": "change_pct", "a": 8.0, "b": 12.4, "places": 1},
                "fc": {"op": "fold_change", "a": 8.0, "b": 12.0, "places": 2},
                "neg": {
                    "op": "abs_diff",
                    "a": {"ref": "P2:2", "literal": "-7.5", "context": "delay was -7.5 ns"},
                    "b": 0,
                    "places": 1,
                },
            }
            nums, origins = litqa.calculate(spec, "Q1.calc", case, texts)
            self.assertEqual(nums["d"], "10.0")
            self.assertEqual(nums["ad"], "10.0")
            self.assertEqual(nums["s2"], "15")
            self.assertEqual(nums["sl"], "60")
            self.assertEqual(nums["m2"], "15.0")
            self.assertEqual(nums["ml"], "20.0")
            self.assertEqual(nums["pr"], "10.0")
            self.assertEqual(nums["rt"], "0.60")
            self.assertEqual(nums["pc"], "60.0")
            self.assertEqual(nums["dp"], "40.0")
            self.assertEqual(nums["cp"], "55.0")
            self.assertEqual(nums["fc"], "1.50")
            self.assertEqual(nums["neg"], "7.5")
            self.assertEqual(origins["neg"][0]["quote"], "delay was −7.5 ns")

    def test_29_calc_hard_reject_wrong_number_and_wrong_group_context(self):
        with tempfile.TemporaryDirectory() as td:
            cpath = _write_json(Path(td) / "case.json", _base_case())
            case = caseio.load_case(cpath)

            # Wrong number not in passage
            d1 = _valid_draft_for_base(cpath)
            d1["answers"][0]["calc"]["drop"]["a"] = {"ref": "P3:1", "literal": "99", "context": "Control achieved 25%"}
            with self.assertRaisesRegex(ValueError, "not found as a whole number"):
                litqa.assemble(case, d1, draft=True)

            # Wrong group context (25 bound to treated group context which holds 15)
            d2 = _valid_draft_for_base(cpath)
            d2["answers"][0]["calc"]["drop"]["a"] = {"ref": "P3:1", "literal": "25", "context": "treated group achieved 15%"}
            with self.assertRaisesRegex(ValueError, "not found as a whole number"):
                litqa.assemble(case, d2, draft=True)

            # Cropped number literal ("50" inside "150")
            d3 = _valid_draft_for_base(cpath)
            d3["answers"][0]["calc"]["drop"]["a"] = {"ref": "P2:1", "literal": "50", "context": "We added 150 µL"}
            with self.assertRaisesRegex(ValueError, "not found as a whole number"):
                litqa.assemble(case, d3, draft=True)

    def test_30_calc_hard_reject_zero_denominator_and_forgotten_calc(self):
        with tempfile.TemporaryDirectory() as td:
            cpath = _write_json(Path(td) / "case.json", _base_case())
            case = caseio.load_case(cpath)

            for op, a_val, b_val in (("ratio", 5, 0), ("percent", 5, 0), ("drop_pct", 0, 5), ("change_pct", 0, 5), ("fold_change", 0, 5)):
                d = _valid_draft_for_base(cpath)
                d["answers"][0]["calc"] = {"drop": {"op": op, "a": a_val, "b": b_val, "places": 1}}
                with self.assertRaisesRegex(ValueError, "zero"):
                    litqa.assemble(case, d, draft=True)

            # Unresolved {{drop}} with calc omitted must hard-reject instead of leaking template!
            d_missing = _valid_draft_for_base(cpath)
            del d_missing["answers"][0]["calc"]
            with self.assertRaisesRegex(ValueError, "unknown calculation"):
                litqa.assemble(case, d_missing, draft=True)

    def test_31_calc_hard_reject_computed_in_reported_or_unlinked_in_answer(self):
        with tempfile.TemporaryDirectory() as td:
            cpath = _write_json(Path(td) / "case.json", _base_case())
            case = caseio.load_case(cpath)

            # {{drop}} inside a reported claim -> hard reject!
            d1 = _valid_draft_for_base(cpath)
            d1["answers"][0]["claims"][1]["kind"] = "reported"
            with self.assertRaisesRegex(ValueError, "must have kind='inferred'"):
                litqa.assemble(case, d1, draft=True)

            # {{drop}} in answer but absent from all claims -> hard reject!
            d2 = _valid_draft_for_base(cpath)
            d2["answers"][0]["claims"] = [d2["answers"][0]["claims"][0]]
            with self.assertRaisesRegex(ValueError, "link the answer's calculation"):
                litqa.assemble(case, d2, draft=True)

    def test_32_benign_enum_autofix_without_crash(self):
        with tempfile.TemporaryDirectory() as td:
            cpath = _write_json(Path(td) / "case.json", _base_case())
            draft = _valid_draft_for_base(cpath)
            draft["answers"][0]["status"] = "partially_answered"
            draft["answers"][0]["unanswered_parts"] = ["未测高温蠕变"]
            draft["answers"][0]["claims"][0]["kind"] = "measured"
            dpath = _write_json(Path(td) / "draft.json", draft)
            opath = Path(td) / "out.json"
            rc, out, err = _run_cli_inproc(["build", "--case", str(cpath), "--draft", str(dpath), "--out", str(opath)])
            self.assertEqual(rc, 0, err)
            self.assertIn("[AUTO-FIX]", out)
            res = json.loads(opath.read_text(encoding="utf-8"))
            self.assertEqual(res["answers"][0]["status"], "partial")
            self.assertEqual(res["answers"][0]["claims"][0]["kind"], "reported")


# ---------------------------------------------------------------------------
# 5. 6 Surgical Soft Advisories & Zero False Positives
# ---------------------------------------------------------------------------

class TestSurgicalSoftAdvisories(unittest.TestCase):
    def test_33_reported_number_fidelity_catches_hallucination(self):
        with tempfile.TemporaryDirectory() as td:
            cpath = _write_json(Path(td) / "case.json", _base_case())
            case = caseio.load_case(cpath)
            draft = _valid_draft_for_base(cpath)
            draft["answers"][0]["claims"][0]["text"] = "标准条件下测得抗拉强度为 24.5 MPa（对照组 25%，处理组 15%）。"
            res, _, cvals = litqa.assemble(case, draft, draft=True)
            advs = litqa.audit_result(case, res, cvals)
            self.assertTrue(any("[reported_number_fidelity]" in a and "24.5" in a for a in advs), advs)

    def test_34_reported_number_fidelity_zero_false_positives(self):
        with tempfile.TemporaryDirectory() as td:
            cpath = _write_json(
                Path(td) / "fp_case.json",
                {
                    "case_id": "c-fp",
                    "paper_id": "p-fp",
                    "material_version": "v1",
                    "paragraphs": [
                        {
                            "paragraph_id": "P1",
                            "section": "3.2 Results",
                            "text": (
                                "Two samples reached 0.50 MPa with 1,000 mg/L feed, k = 0.045 min⁻¹, "
                                "rate 1.5 × 10⁻³ s⁻¹, and 8.0 +/-0.4 LMH/bar (Smith et al.)."
                            ),
                        }
                    ],
                    "questions": [{"question_id": "Q1", "question": "报告数据？"}],
                },
            )
            case = caseio.load_case(cpath)
            draft = {
                "source_key": case["source_key"],
                "answers": [
                    {
                        "question_id": "Q1",
                        "answer": "详见 Q1、表2、图3、第1组与 Section 3.2（3.2 节）：0.5 MPa、1000 mg/L、8.0 ± 0.4 LMH/bar、0.045 min^-1。",
                        "conditions": ["2025 年 3.2 节条件，2 samples"],
                        "status": "answered",
                        "claims": [
                            {
                                "text": (
                                    "针对 Q1，表2、图3、第1批、Table 2、Fig. 1、Section 3.2、3.2 节（2025 年，2024 Smith，"
                                    "两种方法，2 samples，3 groups）显示：压力 0.5 MPa、浓度 1000 mg/L、渗透率 8.0 ± 0.4 LMH/bar、"
                                    "动力学常数 0.045 min^-1 及 0.0015 s^-1。"
                                ),
                                "kind": "reported",
                                "refs": ["P1:1"],
                            }
                        ],
                        "unanswered_parts": [],
                    }
                ],
                "coverage": {"read_sections": ["3.2 Results"], "unread_sections": []},
            }
            res, _, cvals = litqa.assemble(case, draft, draft=True)
            advs = litqa.audit_result(case, res, cvals)
            self.assertEqual(advs, [], f"Unexpected false-positive advisories: {advs}")

    def test_35_table_note_pairing_catches_missing_note_and_erratum(self):
        with tempfile.TemporaryDirectory() as td:
            cpath = _write_json(Path(td) / "case.json", _base_case())
            case = caseio.load_case(cpath)
            draft = _valid_draft_for_base(cpath)
            # Remove P4 (Table 1 Note) from source group so P3 (Table 1) is cited alone.
            draft["source_groups"]["cond"] = ["P2:1"]
            draft["answers"][0]["claims"][0]["text"] = "对照组效率 25%，处理组效率 15%。"
            res, _, cvals = litqa.assemble(case, draft, draft=True)
            advs = litqa.audit_result(case, res, cvals)
            self.assertTrue(any("[table_note_pairing]" in a and "P4" in a for a in advs), advs)

            # Now cite P4 as well -> advisory disappears!
            draft2 = _valid_draft_for_base(cpath)
            res2, _, cvals2 = litqa.assemble(case, draft2, draft=True)
            advs2 = litqa.audit_result(case, res2, cvals2)
            self.assertFalse(any("[table_note_pairing]" in a for a in advs2), advs2)

    def test_36_kind_and_speculation_hygiene_formula_and_hedging(self):
        with tempfile.TemporaryDirectory() as td:
            cpath = _write_json(Path(td) / "case.json", _base_case())
            case = caseio.load_case(cpath)

            # 1) Arithmetic formula in reported claim -> caught!
            d1 = _valid_draft_for_base(cpath)
            d1["answers"][0]["claims"].append({
                "text": "相对降幅为 (25 - 15) / 25 × 100% = 40.0%。",
                "kind": "reported",
                "refs": ["P3:1"],
            })
            r1, _, c1 = litqa.assemble(case, d1, draft=True)
            a1 = litqa.audit_result(case, r1, c1)
            self.assertTrue(any("[kind_and_speculation_hygiene]" in a and "calculation" in a for a in a1), a1)

            # 2) Unattributed speculation quote ("may be due to") -> caught!
            d2 = _valid_draft_for_base(cpath)
            d2["answers"][0]["claims"].append({
                "text": "性能提升源于晶粒尺寸减小。",
                "kind": "reported",
                "refs": ["P5:1"],
            })
            r2, _, c2 = litqa.assemble(case, d2, draft=True)
            a2 = litqa.audit_result(case, r2, c2)
            self.assertTrue(any("[kind_and_speculation_hygiene]" in a and "attribution" in a for a in a2), a2)

            # 3) Properly attributed ("作者认为..." / "作者归因于...") -> SILENT!
            for phrase in ("作者认为性能提升可能源于晶粒尺寸减小。", "作者将其归因于晶粒尺寸减小。"):
                d3 = _valid_draft_for_base(cpath)
                d3["answers"][0]["claims"].append({"text": phrase, "kind": "reported", "refs": ["P5:1"]})
                r3, _, c3 = litqa.assemble(case, d3, draft=True)
                a3 = litqa.audit_result(case, r3, c3)
                self.assertFalse(any("[kind_and_speculation_hygiene]" in a for a in a3), (phrase, a3))

    def test_37_conditions_completeness_advisory(self):
        with tempfile.TemporaryDirectory() as td:
            cpath = _write_json(Path(td) / "case.json", _base_case())
            case = caseio.load_case(cpath)
            draft = _valid_draft_for_base(cpath)
            draft["answers"][0]["conditions"] = []
            res, _, cvals = litqa.assemble(case, draft, draft=True)
            advs = litqa.audit_result(case, res, cvals)
            self.assertTrue(any("[conditions_completeness]" in a for a in advs), advs)

    def test_38_answer_claim_consistency_advisory_and_no_fp(self):
        with tempfile.TemporaryDirectory() as td:
            cpath = _write_json(Path(td) / "case.json", _base_case())
            case = caseio.load_case(cpath)

            # Ungrounded 88.5 MPa in answer -> caught!
            d1 = _valid_draft_for_base(cpath)
            d1["answers"][0]["answer"] = "对照组效率为 25%，处理组为 15%，相对降幅为 {{drop}}%，峰值强度 88.5 MPa。"
            r1, _, c1 = litqa.assemble(case, d1, draft=True)
            a1 = litqa.audit_result(case, r1, c1)
            self.assertTrue(any("[answer_claim_consistency]" in a and "88.5MPa" in a for a in a1), a1)

            # Author-year "2024 Huang et al." in answer must NOT false-fire!
            d2 = _valid_draft_for_base(cpath)
            d2["answers"][0]["answer"] = "如 2024 Huang et al. 报道，对照组效率为 25%，处理组为 15%，相对降幅为 {{drop}}%。"
            r2, _, c2 = litqa.assemble(case, d2, draft=True)
            a2 = litqa.audit_result(case, r2, c2)
            self.assertFalse(any("[answer_claim_consistency]" in a for a in a2), a2)

    def test_39_conflict_coverage_advisory(self):
        with tempfile.TemporaryDirectory() as td:
            cpath = _write_json(
                Path(td) / "conf.json",
                {
                    "case_id": "c-cf",
                    "paper_id": "p-cf",
                    "material_version": "v1",
                    "paragraphs": [
                        {"paragraph_id": "P1", "section": "Abstract", "text": "Catalyst achieved 94.6% tetracycline degradation after 60 min under visible light."},
                        {"paragraph_id": "P2", "section": "Table 1", "text": "Table 1: Tetracycline degradation after 60 min under visible light was 91.4 ± 1.8% (n = 3)."},
                    ],
                    "questions": [{"question_id": "Q1", "question": "降解率是多少？"}],
                },
            )
            case = caseio.load_case(cpath)
            # Cite only P1 without checking P2 -> caught!
            d1 = {
                "source_key": case["source_key"],
                "answers": [{
                    "question_id": "Q1",
                    "answer": "可见光 60 min 四环素降解率为 94.6%。",
                    "conditions": ["可见光，60 min"],
                    "status": "answered",
                    "claims": [{"text": "摘要报告 60 min 可见光下降解率为 94.6%。", "kind": "reported", "refs": ["P1:1"]}],
                    "unanswered_parts": [],
                }],
                "coverage": {"read_sections": ["Abstract", "Table 1"], "unread_sections": []},
            }
            r1, _, _ = litqa.assemble(case, d1, draft=True)
            a1 = litqa.audit_result(case, r1)
            self.assertTrue(any("[conflict_coverage]" in a and "P2" in a for a in a1), a1)

            # Cite both P1 and P2 -> silent!
            d2 = json.loads(json.dumps(d1))
            d2["answers"][0]["status"] = "partial"
            d2["answers"][0]["unanswered_parts"] = ["摘要 94.6% 与表 1 的 91.4 ± 1.8% 存在未决差异"]
            d2["answers"][0]["claims"].append({"text": "表 1 报告降解率为 91.4 ± 1.8%（n = 3）。", "kind": "reported", "refs": ["P2:1"]})
            r2, _, _ = litqa.assemble(case, d2, draft=True)
            a2 = litqa.audit_result(case, r2)
            self.assertFalse(any("[conflict_coverage]" in a for a in a2), a2)

    def test_40_targeted_coverage_alignment_advisory(self):
        with tempfile.TemporaryDirectory() as td:
            cpath = _write_json(Path(td) / "case.json", _base_case())
            case = caseio.load_case(cpath)
            draft = _valid_draft_for_base(cpath)
            # Simulate targeted state where Discussion (P5) was NEVER read and NEVER cited.
            state = {
                "source_key": case["source_key"],
                "inspect_mode": "targeted",
                "read_paragraphs": ["P1", "P2", "P3", "P4"],
                "read_sections": ["Abstract", "Methods", "Table 1", "Table 1 Note"],
            }
            res, _, cvals = litqa.assemble(case, draft, draft=True, state=state)
            advs = litqa.audit_result(case, res, cvals, state=state)
            self.assertTrue(any("[coverage_alignment]" in a and "Discussion" in a for a in advs), advs)

            # Truthful coverage (Discussion in unread_sections) -> silent!
            draft["coverage"] = {
                "read_sections": ["Abstract", "Methods", "Table 1", "Table 1 Note"],
                "unread_sections": [{"section": "Discussion", "reason": "not read"}],
            }
            res2, _, cvals2 = litqa.assemble(case, draft, draft=True, state=state)
            advs2 = litqa.audit_result(case, res2, cvals2, state=state)
            self.assertFalse(any("[coverage_alignment]" in a for a in advs2), advs2)

    def test_41_advisory_cap_at_six_lines(self):
        with tempfile.TemporaryDirectory() as td:
            cpath = _write_json(Path(td) / "case.json", _base_case())
            case = caseio.load_case(cpath)
            draft = _valid_draft_for_base(cpath)
            draft["answers"][0]["conditions"] = []
            draft["answers"][0]["answer"] = "峰值 88.5 MPa，相对降幅 {{drop}}%，其他 77.7 MPa。"
            draft["source_groups"]["cond"] = ["P2:1"]
            for idx in range(5):
                draft["answers"][0]["claims"].append({
                    "text": f"虚构数值 {50 + idx}.5 MPa 且 10 + 5 = 15。",
                    "kind": "reported",
                    "refs": ["P5:1"],
                })
            res, _, cvals = litqa.assemble(case, draft, draft=True)
            advs = litqa.audit_result(case, res, cvals)
            self.assertEqual(len(advs), 6)


# ---------------------------------------------------------------------------
# 6. End-to-End Minimal Example, Dual Mirror, Strict Check, Fallback & Hygiene
# ---------------------------------------------------------------------------

class TestEndToEndMinimalMirrorCheckFallbackAndHygiene(unittest.TestCase):
    def test_42_minimal_example_end_to_end_matches_reference_exact(self):
        with tempfile.TemporaryDirectory() as td:
            skel = Path(td) / "skel.json"
            state = Path(td) / "state.json"
            out = Path(td) / "result.json"

            p1 = _run_cli_subprocess([
                "inspect",
                "--case", str(EXAMPLES_DIR / "case.json"),
                "--draft", str(skel),
                "--state", str(state),
            ])
            self.assertEqual(p1.returncode, 0, p1.stderr)
            self.assertIn("mode=full", p1.stdout)
            self.assertIn("TABLE_NOTE_LINKS: P4->[P5]", p1.stdout)
            self.assertIn("LIMITATIONS_UNMEASURED: P7(", p1.stdout)

            p2 = _run_cli_subprocess([
                "build",
                "--case", str(EXAMPLES_DIR / "case.json"),
                "--draft", str(EXAMPLES_DIR / "draft.json"),
                "--out", str(out),
                "--state", str(state),
            ])
            self.assertEqual(p2.returncode, 0, p2.stderr)
            self.assertIn("[AUDIT] NONE", p2.stdout)

            p3 = _run_cli_subprocess([
                "check",
                "--case", str(EXAMPLES_DIR / "case.json"),
                "--result", str(out),
            ])
            self.assertEqual(p3.returncode, 0, p3.stderr)
            self.assertIn("[AUDIT] NONE", p3.stdout)

            # Byte-for-byte match with committed result.example.json (pure UTF-8 LF)!
            self.assertEqual(out.read_bytes(), (EXAMPLES_DIR / "result.example.json").read_bytes())

    def test_43_build_mirror_writes_byte_identical_copy(self):
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "primary" / "result.json"
            mirror = Path(td) / "legacy" / "answers.json"
            rc, _, err = _run_cli_inproc([
                "build",
                "--case", str(EXAMPLES_DIR / "case.json"),
                "--draft", str(EXAMPLES_DIR / "draft.json"),
                "--out", str(out),
                "--mirror", str(mirror),
            ])
            self.assertEqual(rc, 0, err)
            self.assertTrue(out.is_file() and mirror.is_file())
            self.assertEqual(out.read_bytes(), mirror.read_bytes())
            self.assertNotIn(b"\r", out.read_bytes())

    def test_44_strict_check_rejects_draft_syntax_and_nonverbatim(self):
        with tempfile.TemporaryDirectory() as td:
            cpath = _write_json(Path(td) / "case.json", _base_case())
            case = caseio.load_case(cpath)
            res, _, _ = litqa.assemble(case, _valid_draft_for_base(cpath), draft=True)

            # Draft 'refs' left in formal result -> reject!
            bad1 = json.loads(json.dumps(res))
            bad1["answers"][0]["claims"][0]["refs"] = ["P3:1"]
            with self.assertRaisesRegex(ValueError, "must use 'evidence'"):
                litqa.assemble(case, bad1, draft=False)

            # Non-verbatim ASCII '-' instead of source '−' -> strict check rejects!
            bad2 = json.loads(json.dumps(res))
            bad2["answers"][0]["claims"][0]["evidence"].append({"paragraph_id": "P2", "quote": "delay was -7.5 ns"})
            with self.assertRaisesRegex(ValueError, "does not occur"):
                litqa.assemble(case, bad2, draft=False)

    def test_45_fallback_on_corrupt_and_missing_case(self):
        with tempfile.TemporaryDirectory() as td:
            corrupt = Path(td) / "corrupt.json"
            corrupt.write_text(
                '{"case_id":"BROKEN-01","paper_id":"P-BROKEN","material_version":"v1",'
                '"questions":[{"question_id":"Q1","question":"?"},{"question_id":"Q2","question":"cut',
                encoding="utf-8",
            )
            out1 = Path(td) / "fb1.json"
            mir1 = Path(td) / "fb1_mirror.json"
            p1 = _run_cli_subprocess([
                "fallback", "--case", str(corrupt), "--out", str(out1), "--mirror", str(mir1), "--reason", "JSON truncated"
            ])
            self.assertEqual(p1.returncode, 0, p1.stderr)
            self.assertEqual(out1.read_bytes(), mir1.read_bytes())
            d1 = json.loads(out1.read_text(encoding="utf-8"))
            self.assertEqual(d1["case_id"], "BROKEN-01")
            self.assertEqual([a["question_id"] for a in d1["answers"]], ["Q1", "Q2"])
            self.assertTrue(all(a["status"] == "input_error" and a["unanswered_parts"] for a in d1["answers"]))

            missing = Path(td) / "missing.json"
            out2 = Path(td) / "fb2.json"
            rc2, _, err2 = _run_cli_inproc(["fallback", "--case", str(missing), "--out", str(out2)])
            self.assertEqual(rc2, 0, err2)
            d2 = json.loads(out2.read_text(encoding="utf-8"))
            self.assertEqual(d2["answers"][0]["status"], "input_error")
            self.assertEqual(d2["coverage"]["read_sections"], [])
            self.assertTrue(d2["coverage"]["unread_sections"])

    def test_46_submission_hygiene_frontmatter_utf8_lf_and_no_pycache(self):
        skill_md = SKILL_ROOT / "SKILL.md"
        raw = skill_md.read_bytes()
        # Size budget 7.5 - 10.5 KB
        self.assertGreaterEqual(len(raw), 7500)
        self.assertLessEqual(len(raw), 10752)
        text = raw.decode("utf-8")
        self.assertTrue(text.startswith("---\n"))
        fm_end = text.index("\n---\n", 4)
        fm = text[4:fm_end]
        self.assertIn("name: literature-qa", fm)
        self.assertIn("description:", fm)

        # Every file in submission must be pure UTF-8 (no BOM) and LF-only (no CR), with zero __pycache__!
        pycache_dirs = [p for p in SKILL_ROOT.rglob("__pycache__")]
        self.assertEqual(pycache_dirs, [], f"Found unexpected __pycache__: {pycache_dirs}")

        for p in sorted(SKILL_ROOT.rglob("*")):
            if not p.is_file():
                continue
            b = p.read_bytes()
            self.assertFalse(b.startswith(b"\xef\xbb\xbf"), f"UTF-8 BOM found in {p}")
            self.assertNotIn(b"\r", b, f"CR/CRLF found in {p}")
            b.decode("utf-8")  # Must decode cleanly as UTF-8
            if p.suffix == ".json":
                json.loads(b.decode("utf-8"))

    def test_47_table_note_strict_header_no_cross_bleed_and_erratum_section(self):
        with tempfile.TemporaryDirectory() as td:
            cpath = _write_json(
                Path(td) / "cross.json",
                {
                    "case_id": "c-cross",
                    "paper_id": "p-cross",
                    "material_version": "v1",
                    "paragraphs": [
                        {"paragraph_id": "R2", "section": "3.2 Decode Latency", "text": "Table 2 reports single-GPU decode latency of 16.0 ms/token."},
                        {"paragraph_id": "T2", "section": "Table 2", "text": "Table 2. Latency 16.0 ms/token."},
                        {"paragraph_id": "T2n", "section": "Table 2 Footnotes", "text": "Table 2 Footnotes: Single A100 GPU."},
                        {"paragraph_id": "T3", "section": "Table 3", "text": "Table 3. Scavenger trapping results."},
                        {"paragraph_id": "T3n", "section": "Table 3 Footnotes", "text": "Table 3 Footnotes: Identical reaction conditions to Table 2 (500 mg/L)."},
                        {"paragraph_id": "E1", "section": "Post-Acceptance Erratum to Table 2 and Section 3.2", "text": "Erratum: Table 2 and Section 3.2 value 16.0 ms/token was misprinted and should read 18.0 ms/token."},
                    ],
                    "questions": [{"question_id": "Q1", "question": "Check latency."}],
                },
            )
            wl = litqa.analyze_watchlist(caseio.load_case(cpath))
            self.assertEqual(wl["table_note_links"]["T2"], ["T2n", "E1"])
            self.assertEqual(wl["table_note_links"]["T3"], ["T3n"])
            self.assertNotIn("T3n", wl["table_note_links"]["T2"])
            self.assertEqual(wl["table_note_links"]["R2"], ["E1"])

    def test_48_reverse_table_note_pairing_footnote_without_table(self):
        with tempfile.TemporaryDirectory() as td:
            cpath = _write_json(Path(td) / "case.json", _base_case())
            case = caseio.load_case(cpath)
            draft = {
                "source_key": case["source_key"],
                "answers": [{
                    "question_id": "Q1",
                    "answer": "对照组与处理组各测 20 件。",
                    "conditions": ["n = 20"],
                    "status": "answered",
                    "claims": [{"text": "每组样本量为 20 件，在 20 min 读数。", "kind": "reported", "refs": ["P4:1"]}],
                    "unanswered_parts": [],
                }],
                "coverage": {"read_sections": ["Table 1 Note"], "unread_sections": []},
            }
            res, _, cvals = litqa.assemble(case, draft, draft=True)
            advs = litqa.audit_result(case, res, cvals)
            self.assertTrue(any("[table_note_pairing]" in a and "P3" in a for a in advs), advs)

    def test_49_reported_number_fidelity_chinese_decrease_vs_sign_flip(self):
        with tempfile.TemporaryDirectory() as td:
            cpath = _write_json(
                Path(td) / "neg.json",
                {
                    "case_id": "c-neg",
                    "paper_id": "p-neg",
                    "material_version": "v1",
                    "paragraphs": [
                        {"paragraph_id": "P1", "section": "Results", "text": "HIP reduced yield strength by 240 MPa (1080 to 840 MPa, -22.2%)."}
                    ],
                    "questions": [{"question_id": "Q1", "question": "屈服强度变化？"}],
                },
            )
            case = caseio.load_case(cpath)
            d_ok = {
                "source_key": case["source_key"],
                "answers": [{
                    "question_id": "Q1",
                    "answer": "HIP 后屈服强度由 1080 降至 840 MPa（下降 240 MPa、22.2%）。",
                    "conditions": ["HIP 处理"],
                    "status": "answered",
                    "claims": [{"text": "HIP 后屈服强度由 1080 降至 840 MPa（下降 240 MPa、22.2%）。", "kind": "reported", "refs": ["P1:1"]}],
                    "unanswered_parts": [],
                }],
                "coverage": {"read_sections": ["Results"], "unread_sections": []},
            }
            r_ok, _, c_ok = litqa.assemble(case, d_ok, draft=True)
            self.assertEqual(litqa.audit_result(case, r_ok, c_ok), [])

            d_flip = json.loads(json.dumps(d_ok))
            d_flip["answers"][0]["claims"][0]["text"] = "HIP 后屈服强度由 1080 升至 840 MPa（增加 240 MPa、22.2%）。"
            r_flip, _, c_flip = litqa.assemble(case, d_flip, draft=True)
            advs_flip = litqa.audit_result(case, r_flip, c_flip)
            self.assertTrue(any("[reported_number_fidelity]" in a and "22.2" in a for a in advs_flip), advs_flip)

    def test_50_conflict_scanner_filters_bounds_ranges_and_disjoint_entities(self):
        with tempfile.TemporaryDirectory() as td:
            cpath = _write_json(
                Path(td) / "clean.json",
                {
                    "case_id": "c-clean",
                    "paper_id": "p-clean",
                    "material_version": "v1",
                    "paragraphs": [
                        {"paragraph_id": "P1", "section": "Abstract", "text": "HIP cuts volumetric porosity by 94.7% and g-C3N4 achieves 41.2% removal."},
                        {"paragraph_id": "P2", "section": "Results", "text": "SR cuts tensile residual stress by 90.8%, with max pore 118 µm; Ov-BiVO4 achieves 36.8% removal."},
                        {"paragraph_id": "P3", "section": "Results 3.3", "text": "Subsurface LoF pores (65–112 µm) initiated fracture; AB fatigue strength was 310 MPa."},
                        {"paragraph_id": "P4", "section": "Conclusions", "text": "SR yields a +55 MPa gain (310 to 365 MPa), while BVCN-20 achieves over 91% removal."},
                    ],
                    "questions": [{"question_id": "Q1", "question": "总结结果？"}],
                },
            )
            wl = litqa.analyze_watchlist(caseio.load_case(cpath))
            self.assertEqual(wl["conflict_pairs"], [], f"False conflicts detected: {wl['conflict_pairs']}")

    def test_51_conflict_coverage_scoped_and_deduplicated(self):
        with tempfile.TemporaryDirectory() as td:
            cpath = _write_json(
                Path(td) / "scoped.json",
                {
                    "case_id": "c-sc",
                    "paper_id": "p-sc",
                    "material_version": "v1",
                    "paragraphs": [
                        {"paragraph_id": "P1", "section": "Abstract", "text": "BVCN-20 achieved 94.6% TC removal after 60 min."},
                        {"paragraph_id": "P2", "section": "Results 3.3", "text": "Without scavenger, BVCN-20 achieved 91.4 ± 1.8% TC removal after 60 min."},
                        {"paragraph_id": "P3", "section": "Results 3.5", "text": "Cycle 1 BVCN-20 TC removal was 91.4 ± 1.8%, and post-Cycle-5 XRD showed no phase change."},
                    ],
                    "questions": [
                        {"question_id": "Q1", "question": "核对 60 min 去除率。"},
                        {"question_id": "Q2", "question": "循环后 XRD 晶相是否变化？"},
                    ],
                },
            )
            case = caseio.load_case(cpath)
            draft = {
                "source_key": case["source_key"],
                "answers": [
                    {
                        "question_id": "Q1",
                        "answer": "摘要报 94.6%，第 3.5 节第 1 轮报 91.4 ± 1.8%，存在内部冲突。",
                        "conditions": ["60 min"],
                        "status": "partial",
                        "claims": [
                            {"text": "摘要报 BVCN-20 去除率 94.6%。", "kind": "reported", "refs": ["P1:1"]},
                            {"text": "第 3.5 节第 1 轮报去除率 91.4 ± 1.8%。", "kind": "reported", "refs": ["P3:1"]},
                        ],
                        "unanswered_parts": ["94.6% 与 91.4% 未解冲突"],
                    },
                    {
                        "question_id": "Q2",
                        "answer": "第 5 轮循环后 XRD 显示无晶相变化。",
                        "conditions": ["5 次循环后"],
                        "status": "answered",
                        "claims": [
                            {"text": "第 5 轮循环后 XRD 无晶相变化。", "kind": "reported", "refs": ["P3:1"]},
                        ],
                        "unanswered_parts": [],
                    },
                ],
                "coverage": {"read_sections": ["Abstract", "Results 3.3", "Results 3.5"], "unread_sections": []},
            }
            res, _, cvals = litqa.assemble(case, draft, draft=True)
            advs = litqa.audit_result(case, res, cvals)
            self.assertEqual(advs, [], f"Unexpected scoped conflict advisories: {advs}")

    def test_52_parts_per_question_staging_auto_key_and_coverage(self):
        with tempfile.TemporaryDirectory() as td:
            td_p = Path(td)
            cpath = _write_json(td_p / "case.json", _base_case())
            parts_dir = td_p / "parts"
            spath = td_p / "state.json"
            out_path = td_p / "result.json"

            # Step 1: inspect initializes/cleans --parts and writes state
            rc1, out1, err1 = _run_cli_inproc([
                "inspect", "--case", str(cpath), "--parts", str(parts_dir),
                "--state", str(spath), "--no-skeleton",
            ])
            self.assertEqual(rc1, 0, err1)
            self.assertIn(f"parts={parts_dir}", out1)
            self.assertTrue(parts_dir.is_dir())

            # Step 2: write shared source_groups.json + per-question Q1.json (no source_key/coverage!)
            _write_json(parts_dir / "source_groups.json", {"cond": ["P2:1", "P4:1"]})
            _write_json(parts_dir / "Q1.json", {
                "question_id": "Q1",
                "answer": "标准条件下对照组 25%，处理组 15%，相对降幅 40.0%。",
                "conditions": ["20 min 读数，每组 n = 20"],
                "status": "answered",
                "claims": [
                    {"text": "对照组为 25%，处理组为 15%。", "kind": "reported", "refs": ["@cond", "P3:1"]},
                    {"text": "相对降幅为 (25 - 15) / 25 × 100% = 40.0%。", "kind": "inferred", "refs": ["P3:1"]},
                ],
                "unanswered_parts": [],
            })

            # Step 3: build --parts auto-fills source_key & truthful coverage from --state
            rc2, out2, err2 = _run_cli_inproc([
                "build", "--case", str(cpath), "--parts", str(parts_dir),
                "--out", str(out_path), "--state", str(spath),
            ])
            self.assertEqual(rc2, 0, err2)
            self.assertIn("[AUDIT] NONE", out2)
            res = json.loads(out_path.read_text(encoding="utf-8"))
            self.assertEqual(res["case_id"], "unit-case-01")
            self.assertEqual(len(res["answers"]), 1)
            self.assertEqual(len(res["answers"][0]["claims"][0]["evidence"]), 3)
            self.assertEqual(res["coverage"]["unread_sections"], [])
            self.assertIn("Table 1", res["coverage"]["read_sections"])

    def test_53_parts_rejects_duplicate_question_id_and_empty_dir(self):
        with tempfile.TemporaryDirectory() as td:
            td_p = Path(td)
            cpath = _write_json(td_p / "case.json", _base_case())
            parts_dir = td_p / "parts"
            parts_dir.mkdir()
            out_path = td_p / "result.json"
            spath = td_p / "state.json"

            # Empty parts dir -> rc=2
            rc_empty, _, err_empty = _run_cli_inproc([
                "build", "--case", str(cpath), "--parts", str(parts_dir),
                "--out", str(out_path), "--state", str(spath),
            ])
            self.assertEqual(rc_empty, 2)
            self.assertIn("no *.json", err_empty)

            # Duplicate question_id across two files -> rc=2
            item = {
                "question_id": "Q1",
                "answer": "对照组 25%。",
                "conditions": ["标准条件"],
                "status": "answered",
                "claims": [{"text": "对照组 25%。", "kind": "reported", "refs": ["P3:1", "P4:1"]}],
                "unanswered_parts": [],
            }
            _write_json(parts_dir / "Q1.json", item)
            _write_json(parts_dir / "Q1_dup.json", item)
            rc_dup, _, err_dup = _run_cli_inproc([
                "build", "--case", str(cpath), "--parts", str(parts_dir),
                "--out", str(out_path), "--state", str(spath),
            ])
            self.assertEqual(rc_dup, 2)
            self.assertIn("duplicate question_id", err_dup)


def main() -> int:
    t0 = time.perf_counter()
    loader = unittest.TestLoader()
    suite = loader.loadTestsFromModule(sys.modules[__name__])
    runner = unittest.TextTestRunner(verbosity=2)
    result = runner.run(suite)
    elapsed = time.perf_counter() - t0
    print(f"\n[SUMMARY] tests={result.testsRun} failures={len(result.failures)} errors={len(result.errors)} elapsed={elapsed:.2f}s")
    return 0 if result.wasSuccessful() else 1


if __name__ == "__main__":
    raise SystemExit(main())
