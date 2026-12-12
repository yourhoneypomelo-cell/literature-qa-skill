#!/usr/bin/env python3
"""Comprehensive 131-test verification suite for literature-qa v5.1.2.

Zero external dependencies (Python 3.9+ stdlib unittest). Verifies guardrails,
multi-format ingestion, CASE_INSTRUCTION pass-through, manifest gap checks,
60 KB chunking under the 8 KB tool-output pruner limit, 5 core + 3 silent radars,
5-level quote grounding/repair, polarity/inline-math/cite-parity/unanswered-sync
guards, zero-FP bilingual numeric tracing & attribution, dynamic output_contract
adaptation, 5-deliverable atomic emission, JSON Schema alignment, adversarial
ablation, cross-repo doc version consistency, and package hygiene.
"""

from __future__ import annotations

import sys

sys.dont_write_bytecode = True

import csv
import json
import pathlib
import re
import shutil
import subprocess
import tempfile
import unittest
import zipfile

ROOT = pathlib.Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import guardrails as G  # noqa: E402
import litqa as L  # noqa: E402

LITQA = SCRIPTS / "litqa.py"
DEMO = ROOT / "examples" / "minimal"


def _run_cli(args: list[str], env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(LITQA), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=env,
    )


def _make_docx(path: pathlib.Path, paragraphs: list[str]) -> None:
    ns = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
    body = "".join(f"<w:p><w:r><w:t>{p}</w:t></w:r></w:p>" for p in paragraphs)
    xml = f'<?xml version="1.0" encoding="UTF-8"?><w:document xmlns:w="{ns}"><w:body>{body}</w:body></w:document>'
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("word/document.xml", xml.encode("utf-8"))


class TestGuardrailsCore(unittest.TestCase):
    def test_01_strict_json_rejects_dup_key(self) -> None:
        with self.assertRaises(ValueError):
            G.read_json_strict('{"a": 1, "a": 2}')

    def test_02_strict_json_rejects_nan_inf(self) -> None:
        for bad in ('{"x": NaN}', '{"x": Infinity}', '{"x": -Infinity}'):
            with self.assertRaises(ValueError):
                G.read_json_strict(bad)

    def test_03_atomic_json_write_lf_utf8(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p = pathlib.Path(td) / "out.json"
            sha = G.write_json_atomic(p, {"中文": "测试", "n": 42})
            raw = p.read_bytes()
            self.assertNotIn(b"\r\n", raw)
            self.assertEqual(sha, G.sha256_file(p))
            self.assertEqual(G.read_json_strict(p)["中文"], "测试")

    def test_04_json_equal_type_strict_bool_vs_int(self) -> None:
        self.assertFalse(G.json_equal(True, 1))
        self.assertFalse(G.json_equal(False, 0))
        self.assertTrue(G.json_equal({"a": [1, 2.0]}, {"a": [1.0, 2]}))

    def test_05_safe_eval_expr_basic_and_blocks_pow_dos(self) -> None:
        self.assertAlmostEqual(G.safe_eval_expr("(12.4 - 8.0) / 8.0 * 100"), 55.0)
        with self.assertRaises(ValueError):
            G.safe_eval_expr("9 ** 9 ** 9")
        with self.assertRaises(ValueError):
            G.safe_eval_expr("__import__('os').system('echo hi')")

    def test_06_double_numeric_boundary_rejects_50_inside_150(self) -> None:
        src = "The reagent volume was 150 µL per reaction."
        self.assertEqual(G.find_with_numeric_boundary("50 µL", src), -1)
        self.assertNotEqual(G.find_with_numeric_boundary("150 µL", src), -1)

    def test_07_double_numeric_boundary_rejects_decimal_slice(self) -> None:
        src = "The measured error was 0.25% across trials."
        self.assertEqual(G.find_with_numeric_boundary("25% across", src), -1)
        self.assertEqual(G.find_with_numeric_boundary("0.2", src), -1)
        self.assertNotEqual(G.find_with_numeric_boundary("0.25%", src), -1)

    def test_08_quote_grounding_l1_exact(self) -> None:
        src = "Pure water permeance reached 12.4 ± 0.5 LMH/bar at 25 °C."
        r = G.ground_quote_in_paragraph("12.4 ± 0.5 LMH/bar", src)
        self.assertTrue(r["matched"])
        self.assertEqual(r["verified"], "verbatim")
        self.assertEqual(r["level"], "L1_exact")

    def test_09_quote_grounding_l2_unicode_dash_curly_quote(self) -> None:
        src = "The authors' “high-flux” membrane showed 8.0−12.4 LMH/bar."
        r = G.ground_quote_in_paragraph('The authors\' "high-flux" membrane showed 8.0-12.4 LMH/bar.', src)
        self.assertTrue(r["matched"])
        self.assertEqual(r["verified"], "verbatim")
        self.assertEqual(r["level"], "L2_norm")

    def test_10_quote_grounding_l3_jats_spacing(self) -> None:
        src = "Peak efficiency reached 98.1 % under simulated ( UV ) sunlight. Another sentence follows."
        r = G.ground_quote_in_paragraph("Peak efficiency reached 98.1% under simulated (UV) sunlight.", src)
        self.assertTrue(r["matched"])
        self.assertEqual(r["level"], "L3_jats")
        # Adjacent distinct numbers must NOT glue into a different number
        r_bad = G.ground_quote_in_paragraph("samples 1234 tested", "samples 12 34 tested")
        self.assertFalse(r_bad["matched"])

    def test_11_quote_grounding_l4_elided_and_ellipsis_anchor(self) -> None:
        src = "Membranes were tested at 0.6 MPa across three independent coupons for 2 h."
        # Both fragments match verbatim in order -> L4_elided (verbatim)
        r = G.ground_quote_in_paragraph("Membranes were tested ... across three independent coupons for 2 h.", src)
        self.assertTrue(r["matched"])
        self.assertEqual(r["level"], "L4_elided")
        self.assertEqual(r["verified"], "verbatim")
        # Only one fragment matches -> fallback L4_ellipsis (repaired_to_source)
        r2 = G.ground_quote_in_paragraph("Nonexistent prefix ... across three independent coupons for 2 h.", src)
        self.assertTrue(r2["matched"])
        self.assertEqual(r2["level"], "L4_ellipsis")
        self.assertEqual(r2["verified"], "repaired_to_source")

    def test_12_quote_grounding_l5_fuzzy_snap_and_numeric_invariant(self) -> None:
        src = "Cross-flow nanofiltration performance was evaluated at 0.6 MPa and 25 °C."
        r = G.ground_quote_in_paragraph("Cross-flow nanofiltration performance was tested at 0.6 MPa and 25 °C.", src)
        self.assertTrue(r["matched"])
        self.assertEqual(r["level"], "L5_fuzzy")
        self.assertIn("evaluated at 0.6 MPa", r["quote"])

    def test_13_quote_grounding_l5_rejects_wrong_number(self) -> None:
        src = "Cross-flow nanofiltration performance was evaluated at 0.6 MPa and 25 °C."
        r = G.ground_quote_in_paragraph("Cross-flow nanofiltration performance was evaluated at 0.9 MPa and 25 °C.", src)
        self.assertFalse(r["matched"])
        self.assertEqual(r["verified"], "NOT_FOUND")

    def test_14_zero_fp_chinese_structural_indices_masked(self) -> None:
        claim = "根据表 2、图 3 和第 3.2 节（Table 1, Fig. 2a, P12, 2025），样品降解率为 94.6%。"
        nums = G.extract_claim_numbers_zero_fp(claim)
        self.assertEqual(nums, ["94.6"])

    def test_15_zero_fp_chemical_subscripts_masked(self) -> None:
        claim = "TiO2 与 Al2O3 复合物在 CO2 和 H2O 体系中产率为 18.5 mmol/g。"
        nums = G.extract_claim_numbers_zero_fp(claim)
        self.assertEqual(nums, ["18.5"])

    def test_16_zero_fp_chinese_decrease_sign_match(self) -> None:
        bank = G.source_number_bank("The latency changed by -22.2% relative to baseline.")
        self.assertTrue(G.claim_number_matches_bank("22.2", "相对基线延迟下降 22.2%。", bank))

    def test_17_zero_fp_float_and_wordnum_variants(self) -> None:
        bank = G.source_number_bank("Two reactors ran at 1.00 bar with 1,200 rpm.")
        self.assertTrue(G.claim_number_matches_bank("2", "2 个反应器运行。", bank))
        self.assertTrue(G.claim_number_matches_bank("1", "压力 1 bar。", bank))
        self.assertTrue(G.claim_number_matches_bank("1200", "转速 1200 rpm。", bank))

    def test_18_contract_adapter_enum_and_additional_properties_false(self) -> None:
        case_obj = {
            "case_id": "C-STRICT",
            "output_contract": {
                "type": "object",
                "additionalProperties": False,
                "required": ["case_id", "status", "result", "custom_notes"],
                "properties": {
                    "case_id": {"type": "string"},
                    "status": {"type": "string", "enum": ["completed", "incomplete", "failed"]},
                    "result": {"type": "object"},
                    "custom_notes": {"type": "string"},
                },
            },
        }
        adapted = G.adapt_result_to_contract(
            {"case_id": "WRONG", "status": "answered", "result": {"answers": []}, "extra_key": 1},
            case_obj,
        )
        self.assertEqual(adapted["case_id"], "C-STRICT")
        self.assertEqual(adapted["status"], "completed")
        self.assertIn("custom_notes", adapted)
        self.assertNotIn("extra_key", adapted)
        self.assertIn("_extended_metadata", adapted["result"])


class TestIngestionAndManifest(unittest.TestCase):
    def test_19_prep_inline_case_and_preserves_int_case_id(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p = pathlib.Path(td)
            inp, work, out = p / "in", p / "work", p / "out"
            inp.mkdir()
            case = {
                "case_id": 1042,
                "paper_id": "P-INT",
                "case_input_version": "v3.2",
                "questions": [{"question_id": "Q1", "question": "主要结果是什么？"}],
                "paragraphs": [{"paragraph_id": "P1", "section": "Results", "text": "Yield was 88.4% at 300 K."}],
            }
            (inp / "case.json").write_text(json.dumps(case), encoding="utf-8")
            r = _run_cli(["prep", "--input", str(inp), "--work", str(work), "--out", str(out)])
            self.assertEqual(r.returncode, 0, r.stderr)
            idx = G.read_json_strict(work / "litqa" / "index.json")
            self.assertIs(type(idx["case_id"]), int)
            self.assertEqual(idx["case_id"], 1042)
            self.assertEqual(idx["material_version"], "v3.2")

    def test_20_prep_external_referenced_json_file(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p = pathlib.Path(td)
            inp, work, out = p / "in", p / "work", p / "out"
            inp.mkdir()
            (inp / "paper.json").write_text(json.dumps({
                "paper_id": "EXT-99",
                "material_version": "ext-v2",
                "paragraphs": [{"paragraph_id": "E1", "section": "Abstract", "text": "Catalyst achieved 95% removal in 30 min."}],
            }), encoding="utf-8")
            (inp / "case.json").write_text(json.dumps({
                "case_id": "EXT-CASE",
                "material_file": "paper.json",
                "questions": [{"question_id": "Q1", "question": "去除率是多少？"}],
            }), encoding="utf-8")
            r = _run_cli(["prep", "--input", str(inp), "--work", str(work), "--out", str(out)])
            self.assertEqual(r.returncode, 0)
            idx = G.read_json_strict(work / "litqa" / "index.json")
            self.assertEqual(idx["paper_id"], "EXT-99")
            self.assertEqual(len(idx["paragraphs"]), 1)
            self.assertEqual(idx["paragraphs"][0]["id"], "E1")

    def test_21_prep_missing_referenced_file_input_gap(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p = pathlib.Path(td)
            inp, work, out = p / "in", p / "work", p / "out"
            inp.mkdir()
            (inp / "case.json").write_text(json.dumps({
                "case_id": "MISS-REF",
                "material_file": "absent_paper.json",
                "questions": [{"question_id": "Q1", "question": "测试缺失文件？"}],
            }), encoding="utf-8")
            r = _run_cli(["prep", "--input", str(inp), "--work", str(work), "--out", str(out)])
            self.assertIn("input_gap", r.stdout)
            self.assertIn("absent_paper.json", r.stdout)

    def test_22_prep_sibling_markdown_with_id_markers(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p = pathlib.Path(td)
            inp, work, out = p / "in", p / "work", p / "out"
            inp.mkdir()
            (inp / "paper.md").write_text(
                "# Abstract\n[P01]: Novel alloy reached 1120 MPa tensile strength.\n\n# Methods\n[P02]: Tested at 298 K.\n",
                encoding="utf-8",
            )
            (inp / "case.json").write_text(json.dumps({
                "case_id": "MD-CASE",
                "questions": [{"question_id": "Q1", "question": "抗拉强度是多少？"}],
            }), encoding="utf-8")
            _run_cli(["prep", "--input", str(inp), "--work", str(work), "--out", str(out)])
            idx = G.read_json_strict(work / "litqa" / "index.json")
            self.assertEqual([u["id"] for u in idx["paragraphs"]], ["P01", "P02"])
            self.assertEqual(idx["paragraphs"][0]["role"], "abstract")
            self.assertEqual(idx["paragraphs"][1]["role"], "methods")

    def test_23_prep_companion_jsonl_paragraphs(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p = pathlib.Path(td)
            inp, work, out = p / "in", p / "work", p / "out"
            inp.mkdir()
            lines = [
                json.dumps({"paragraph_id": "J1", "section": "Results", "text": "Throughput reached 420 tokens/s."}),
                json.dumps({"paragraph_id": "J2", "section": "Results", "text": "Latency was 12.5 ms."}),
            ]
            (inp / "corpus.jsonl").write_text("\n".join(lines), encoding="utf-8")
            (inp / "case.json").write_text(json.dumps({"case_id": "JL", "questions": ["吞吐多少？"]}), encoding="utf-8")
            _run_cli(["prep", "--input", str(inp), "--work", str(work), "--out", str(out)])
            idx = G.read_json_strict(work / "litqa" / "index.json")
            self.assertEqual([u["id"] for u in idx["paragraphs"]], ["J1", "J2"])

    def test_24_prep_companion_xml_and_html_extraction(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p = pathlib.Path(td)
            inp, work, out = p / "in", p / "work", p / "out"
            inp.mkdir()
            (inp / "article.xml").write_text(
                "<article><sec><p>[X1]: Bandgap measured at 2.45 eV via UV-Vis DRS.</p></sec></article>",
                encoding="utf-8",
            )
            (inp / "case.json").write_text(json.dumps({"case_id": "XML1", "questions": ["带隙？"]}), encoding="utf-8")
            _run_cli(["prep", "--input", str(inp), "--work", str(work), "--out", str(out)])
            idx = G.read_json_strict(work / "litqa" / "index.json")
            self.assertTrue(any("2.45 eV" in u["text"] for u in idx["paragraphs"]))

    def test_25_prep_companion_tex_comment_stripping(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p = pathlib.Path(td)
            inp, work, out = p / "in", p / "work", p / "out"
            inp.mkdir()
            (inp / "paper.tex").write_text(
                "% secret comment 999\n[T1]: Real accuracy was 91.2\\% on ImageNet.\n",
                encoding="utf-8",
            )
            (inp / "case.json").write_text(json.dumps({"case_id": "TEX1", "questions": ["准确率？"]}), encoding="utf-8")
            _run_cli(["prep", "--input", str(inp), "--work", str(work), "--out", str(out)])
            idx = G.read_json_strict(work / "litqa" / "index.json")
            joined = " ".join(u["text"] for u in idx["paragraphs"])
            self.assertIn("91.2", joined)
            self.assertNotIn("999", joined)

    def test_26_prep_companion_docx_zip_extraction(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p = pathlib.Path(td)
            inp, work, out = p / "in", p / "work", p / "out"
            inp.mkdir()
            _make_docx(inp / "manuscript.docx", ["[D1]: Catalyst retained 92% activity after 5 cycles."])
            (inp / "case.json").write_text(json.dumps({"case_id": "DOCX1", "questions": ["循环稳定性？"]}), encoding="utf-8")
            _run_cli(["prep", "--input", str(inp), "--work", str(work), "--out", str(out)])
            idx = G.read_json_strict(work / "litqa" / "index.json")
            self.assertEqual(idx["paragraphs"][0]["id"], "D1")
            self.assertIn("92%", idx["paragraphs"][0]["text"])

    def test_27_prep_table_rows_cells_2d_array_formatting(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p = pathlib.Path(td)
            inp, work, out = p / "in", p / "work", p / "out"
            inp.mkdir()
            case = {
                "case_id": "TAB2D",
                "questions": [{"question_id": "Q1", "question": "B 模型得分？"}],
                "paragraphs": [{
                    "paragraph_id": "T1",
                    "kind": "table",
                    "caption": "Table 1. Benchmark scores.",
                    "rows": [["Model", "Score"], ["Model A", "81.2"], ["Model B", "86.7"]],
                }],
            }
            (inp / "case.json").write_text(json.dumps(case), encoding="utf-8")
            _run_cli(["prep", "--input", str(inp), "--work", str(work), "--out", str(out)])
            idx = G.read_json_strict(work / "litqa" / "index.json")
            self.assertIn("Model B | 86.7", idx["paragraphs"][0]["text"])

    def test_28_prep_unnumbered_text_synthesizes_ids_with_warning(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p = pathlib.Path(td)
            inp, work, out = p / "in", p / "work", p / "out"
            inp.mkdir()
            (inp / "plain.txt").write_text("First plain paragraph with experimental data 42 K.\n\nSecond paragraph discussing results.", encoding="utf-8")
            (inp / "case.json").write_text(json.dumps({"case_id": "PLAIN", "questions": ["温度？"]}), encoding="utf-8")
            r = _run_cli(["prep", "--input", str(inp), "--work", str(work), "--out", str(out)])
            self.assertIn("paragraph_ids_synthesized", r.stdout)

    def test_29_prep_manifest_missing_ids_triggers_input_gap(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p = pathlib.Path(td)
            inp, work, out = p / "in", p / "work", p / "out"
            inp.mkdir()
            case = {
                "case_id": "MAN1",
                "paragraph_manifest": ["P1", "P2", "P3"],
                "questions": [{"question_id": "Q1", "question": "测试缺段？"}],
                "paragraphs": [{"paragraph_id": "P1", "text": "Only P1 present."}],
            }
            (inp / "case.json").write_text(json.dumps(case), encoding="utf-8")
            r = _run_cli(["prep", "--input", str(inp), "--work", str(work), "--out", str(out)])
            self.assertIn("input_gap: 2/3 manifest", r.stdout)

    def test_30_prep_empty_and_binary_companion_quarantined(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p = pathlib.Path(td)
            inp, work, out = p / "in", p / "work", p / "out"
            inp.mkdir()
            (inp / "empty.txt").write_bytes(b"")
            (inp / "corrupt.txt").write_bytes(b"abc\x00\x00binary")
            (inp / "case.json").write_text(json.dumps({
                "case_id": "QUAR",
                "questions": ["Q?"],
                "paragraphs": [{"paragraph_id": "P1", "text": "Valid text 10 mg."}],
            }), encoding="utf-8")
            _run_cli(["prep", "--input", str(inp), "--work", str(work), "--out", str(out)])
            idx = G.read_json_strict(work / "litqa" / "index.json")
            self.assertEqual(len(idx["unreadable_files"]), 2)

    def test_31_prep_missing_or_corrupt_case_json_input_error(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p = pathlib.Path(td)
            inp, work, out = p / "in", p / "work", p / "out"
            inp.mkdir()
            (inp / "case.json").write_text("{broken json", encoding="utf-8")
            r = _run_cli(["prep", "--input", str(inp), "--work", str(work), "--out", str(out)])
            self.assertEqual(r.returncode, 0)
            self.assertIn("input_error", r.stdout)
            skel = G.read_json_strict(out / "result.json")
            self.assertEqual(skel["status"], "input_error")


class TestChunkingAndSearch(unittest.TestCase):
    def _build_60kb_case(self, inp: pathlib.Path) -> None:
        paras = []
        for i in range(1, 61):
            sec = ["Abstract", "Methods", "Results", "Discussion", "Conclusion"][min(4, (i - 1) // 12)]
            body = f"Paragraph {i} reports measurement M{i} = {10.5 + i:.1f} MPa under controlled thermal treatment. " * 12
            paras.append({"paragraph_id": f"P{i:03d}", "section": sec, "text": body.strip()})
        paras.append({"paragraph_id": "R001", "section": "References", "kind": "reference", "text": "[1] Smith et al., 2022."})
        case = {
            "case_id": "LONG-60KB",
            "paper_id": "PAPER-60KB",
            "material_version": "v3",
            "questions": [
                {"question_id": "Q1", "question": "结果 M15 是多少？测试条件是什么？"},
                {"question_id": "Q2", "question": "结果 M45 是多少？"},
            ],
            "paragraphs": paras,
        }
        (inp / "case.json").write_text(json.dumps(case), encoding="utf-8")

    def test_32_60kb_long_paper_prep_digest_under_7200_chars(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p = pathlib.Path(td)
            inp, work, out = p / "in", p / "work", p / "out"
            inp.mkdir()
            self._build_60kb_case(inp)
            r = _run_cli(["prep", "--input", str(inp), "--work", str(work), "--out", str(out)])
            self.assertEqual(r.returncode, 0)
            self.assertLess(len(r.stdout), 7200)

    def test_33_60kb_long_paper_every_chunk_under_7200_chars(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p = pathlib.Path(td)
            inp, work, out = p / "in", p / "work", p / "out"
            inp.mkdir()
            self._build_60kb_case(inp)
            _run_cli(["prep", "--input", str(inp), "--work", str(work), "--out", str(out)])
            idx = G.read_json_strict(work / "litqa" / "index.json")
            self.assertGreaterEqual(len(idx["chunks"]), 8)
            for c in range(1, len(idx["chunks"]) + 1):
                rc = _run_cli(["read", str(c), "--work", str(work)])
                self.assertEqual(rc.returncode, 0)
                self.assertLess(len(rc.stdout), 7200, f"chunk {c} exceeded 7200 chars")

    def test_34_read_range_stops_before_8kb_limit(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p = pathlib.Path(td)
            inp, work, out = p / "in", p / "work", p / "out"
            inp.mkdir()
            self._build_60kb_case(inp)
            _run_cli(["prep", "--input", str(inp), "--work", str(work), "--out", str(out)])
            rc = _run_cli(["read", "1", "5", "--work", str(work)])
            self.assertLess(len(rc.stdout), 7500)
            self.assertIn("stopped before chunk", rc.stdout)

    def test_35_very_long_single_paragraph_segmented_show_at_2(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p = pathlib.Path(td)
            inp, work, out = p / "in", p / "work", p / "out"
            inp.mkdir()
            long_txt = ("A" * 5800) + "UNIQUE_TAIL_MARKER_9876" + ("B" * 200)
            (inp / "case.json").write_text(json.dumps({
                "case_id": "SEG",
                "questions": ["Q?"],
                "paragraphs": [{"paragraph_id": "P1", "section": "Results", "text": long_txt}],
            }), encoding="utf-8")
            _run_cli(["prep", "--input", str(inp), "--work", str(work), "--out", str(out)])
            r1 = _run_cli(["read", "1", "--work", str(work)])
            self.assertIn("show P1@2", r1.stdout)
            r2 = _run_cli(["show", "P1@2", "--work", str(work)])
            self.assertIn("UNIQUE_TAIL_MARKER_9876", r2.stdout)

    def test_36_show_sents_mode_prints_exact_span_indices(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p = pathlib.Path(td)
            inp, work, out = p / "in", p / "work", p / "out"
            inp.mkdir()
            shutil.copy2(DEMO / "case.json", inp / "case.json")
            _run_cli(["prep", "--input", str(inp), "--work", str(work), "--out", str(out)])
            r = _run_cli(["show", "P6", "--sents", "--work", str(work)])
            self.assertIn("[P6:1]", r.stdout)
            self.assertIn("[P6:2]", r.stdout)

    def test_37_grep_smart_case_lower_insensitive_upper_sensitive(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p = pathlib.Path(td)
            inp, work, out = p / "in", p / "work", p / "out"
            inp.mkdir()
            (inp / "case.json").write_text(json.dumps({
                "case_id": "SC",
                "questions": ["Q?"],
                "paragraphs": [
                    {"paragraph_id": "P1", "text": "APS coating had 5% porosity."},
                    {"paragraph_id": "P2", "text": "maps of porosity were plotted."},
                ],
            }), encoding="utf-8")
            _run_cli(["prep", "--input", str(inp), "--work", str(work), "--out", str(out)])
            r_low = _run_cli(["grep", "aps", "--work", str(work)])
            r_up = _run_cli(["grep", r"\bAPS\b", "--work", str(work)])
            self.assertIn("2 matching paragraphs", r_low.stdout)
            self.assertIn("1 matching paragraphs", r_up.stdout)

    def test_38_grep_output_capped_under_7200_chars_and_logged(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p = pathlib.Path(td)
            inp, work, out = p / "in", p / "work", p / "out"
            inp.mkdir()
            self._build_60kb_case(inp)
            _run_cli(["prep", "--input", str(inp), "--work", str(work), "--out", str(out)])
            rg = _run_cli(["grep", "MPa", "--max", "60", "--work", str(work)])
            self.assertLess(len(rg.stdout), 7200)
            log = G.read_json_strict(work / "litqa" / "read_log.json")
            self.assertEqual(len(log["searches"]), 1)
            self.assertEqual(log["searches"][0]["hits"], 60)

    def test_39_coverage_built_strictly_from_read_log_not_self_reported(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p = pathlib.Path(td)
            inp, work, out = p / "in", p / "work", p / "out"
            inp.mkdir()
            self._build_60kb_case(inp)
            _run_cli(["prep", "--input", str(inp), "--work", str(work), "--out", str(out)])
            _run_cli(["read", "1", "--work", str(work)])
            _run_cli(["final", "--work", str(work), "--out", str(out)])
            res = G.read_json_strict(out / "result.json")
            self.assertFalse(res["coverage"]["paragraphs_read"].startswith("60/60"))
            self.assertTrue(len(res["coverage"]["unread_sections"]) >= 1)

    def test_40_references_excluded_from_chunks_and_explained_in_coverage(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p = pathlib.Path(td)
            inp, work, out = p / "in", p / "work", p / "out"
            inp.mkdir()
            shutil.copy2(DEMO / "case.json", inp / "case.json")
            _run_cli(["prep", "--input", str(inp), "--work", str(work), "--out", str(out)])
            _run_cli(["read", "1", "--work", str(work)])
            _run_cli(["final", "--work", str(work), "--out", str(out)])
            res = G.read_json_strict(out / "result.json")
            self.assertEqual(res["coverage"]["paragraphs_read"], "7/7 non-reference paragraphs")
            self.assertTrue(any("References" in s["section"] for s in res["coverage"]["unread_sections"]))


class TestWatchlistAndRadars(unittest.TestCase):
    def test_41_orphan_number_detected_in_abstract_and_conclusion(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p = pathlib.Path(td)
            inp, work, out = p / "in", p / "work", p / "out"
            inp.mkdir()
            shutil.copy2(DEMO / "case.json", inp / "case.json")
            r = _run_cli(["prep", "--input", str(inp), "--work", str(work), "--out", str(out)])
            self.assertIn("CHECK ORPHAN_NUMBERS", r.stdout)
            self.assertIn("98.5", r.stdout)

    def test_42_table_sanity_catches_f1_outside_precision_recall(self) -> None:
        paras = [{"id": "T1", "role": "results", "text": "Model | Precision | Recall | F1\nM1 | 0.81 | 0.72 | 0.91"}]
        hits = L._detect_table_sanity(paras)
        self.assertEqual(len(hits), 1)
        self.assertIn("0.91", hits[0])

    def test_43_table_sanity_catches_f1_harmonic_mean_mismatch(self) -> None:
        # P=90, R=50 -> harmonic mean = 64.29; arithmetic mean 70.0 lies inside [50,90] yet fails harmonic check!
        paras = [{"id": "T2", "role": "results", "text": "Model | Precision (%) | Recall (%) | F1 (%)\nM2 | 90.0 | 50.0 | 70.0"}]
        hits = L._detect_table_sanity(paras)
        self.assertEqual(len(hits), 1)
        self.assertIn("64.29", hits[0])

    def test_44_table_sanity_accepts_valid_f1_no_fp(self) -> None:
        paras = [{"id": "T3", "role": "results", "text": "Model | Precision | Recall | F1\nGood | 0.80 | 0.60 | 0.686"}]
        self.assertEqual(L._detect_table_sanity(paras), [])

    def test_45_table_note_links_scoped_no_cross_bleed(self) -> None:
        paras = [
            {"id": "P10", "role": "results", "kind": "table", "section": "Results", "text": "Table 1. Data A.\nA | B\n1 | 2"},
            {"id": "P11", "role": "results", "kind": "footnote", "section": "Results", "text": "Table 1 note: n = 3 mean ± SD."},
            {"id": "P20", "role": "results", "kind": "table", "section": "Results", "text": "Table 2. Data B.\nC | D\n3 | 4"},
            {"id": "P21", "role": "results", "kind": "footnote", "section": "Results", "text": "Table 2 note: n = 5 median."},
        ]
        wl = L._detect_watchlist(paras)
        self.assertEqual(wl["table_note_links"].get("P10"), ["P11"])
        self.assertEqual(wl["table_note_links"].get("P20"), ["P21"])

    def test_46_errata_and_limitations_watchlist_detected(self) -> None:
        paras = [
            {"id": "P1", "role": "errata", "kind": "paragraph", "section": "Erratum", "text": "Correction to Table 1: 8.0 should read 8.2."},
            {"id": "P2", "role": "limitations", "kind": "paragraph", "section": "Limitations", "text": "Long-term toxicity was not measured."},
        ]
        wl = L._detect_watchlist(paras)
        self.assertIn("P1", wl["errata_pids"])
        self.assertIn("P2", wl["limitation_pids"])

    def test_47_subquestion_splitter_handles_chinese_and_numbered_parts(self) -> None:
        p1 = L._split_question_parts("渗透率提高了多少？作者如何解释？是否测了长期稳定性？")
        self.assertEqual([x["part"] for x in p1], ["a", "b", "c"])
        p2 = L._split_question_parts("请说明：(1) 基线精度是多少；(2) 误差来源是什么。")
        self.assertEqual([x["part"] for x in p2], ["a", "b"])


class TestFinalVerificationAndDelivery(unittest.TestCase):
    def _prep_demo(self, td: pathlib.Path) -> tuple[pathlib.Path, pathlib.Path, pathlib.Path]:
        inp, work, out = td / "in", td / "work", td / "out"
        inp.mkdir()
        shutil.copy2(DEMO / "case.json", inp / "case.json")
        _run_cli(["prep", "--input", str(inp), "--work", str(work), "--out", str(out)])
        _run_cli(["read", "1", "--work", str(work)])
        return inp, work, out

    def test_48_early_skeleton_checkpoint_and_cleared_by_final(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            _, work, out = self._prep_demo(pathlib.Path(td))
            self.assertTrue((out / "result.json").is_file())
            self.assertTrue((work / "litqa" / ".checkpoint_sha").is_file())
            self.assertEqual(G.read_json_strict(out / "result.json")["status"], "partial")
            for f in ("ans_1.json", "ans_2.json", "ans_3.json"):
                shutil.copy2(DEMO / f, work / "litqa" / f)
            _run_cli(["final", "--work", str(work), "--out", str(out), "--strict"])
            self.assertFalse((work / "litqa" / ".checkpoint_sha").is_file())
            self.assertEqual(G.read_json_strict(out / "result.json")["status"], "answered")

    def test_49_compact_refs_and_source_groups_expansion(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            _, work, out = self._prep_demo(pathlib.Path(td))
            (work / "litqa" / "source_groups.json").write_text(json.dumps({"std": ["P2:1", "P5:1"]}), encoding="utf-8")
            (work / "litqa" / "ans_1.json").write_text(json.dumps({
                "question_id": "Q1", "status": "answered", "answer": "(a) 12.4 vs 8.0 (b) 通道",
                "conditions": ["0.6 MPa, 25 °C, pH 7.0, 1000 mg/L Na2SO4, n=3"],
                "claims": [
                    {"part": "a", "text": "标准条件 0.6 MPa、25 °C、pH 7.0、n = 3，测试 2 h。", "basis": "measured", "refs": ["@std"]},
                    {"part": "b", "text": "作者推测源于亲水纳米通道。", "basis": "author_interpretation", "refs": ["P6:1"]},
                ],
                "not_reported": [], "unanswered_parts": [], "conflicts": [],
            }, ensure_ascii=False), encoding="utf-8")
            shutil.copy2(DEMO / "ans_2.json", work / "litqa" / "ans_2.json")
            shutil.copy2(DEMO / "ans_3.json", work / "litqa" / "ans_3.json")
            r = _run_cli(["final", "--work", str(work), "--out", str(out), "--strict"])
            self.assertEqual(r.returncode, 0, r.stdout)
            res = G.read_json_strict(out / "result.json")
            pids = [e["paragraph_id"] for e in res["answers"][0]["claims"][0]["evidence"]]
            self.assertEqual(pids, ["P2", "P5"])

    def test_50_dual_evidence_and_refs_deduplicated(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            _, work, out = self._prep_demo(pathlib.Path(td))
            for f in ("ans_1.json", "ans_2.json", "ans_3.json"):
                shutil.copy2(DEMO / f, work / "litqa" / f)
            d1 = G.read_json_strict(work / "litqa" / "ans_1.json")
            d1["claims"][0]["evidence"].append({"paragraph_id": "P5", "quote": "Table 1 note: Values represent mean ± SD across n = 3 independent membrane coupons tested for 2 h."})
            G.write_json_atomic(work / "litqa" / "ans_1.json", d1)
            _run_cli(["final", "--work", str(work), "--out", str(out), "--strict"])
            res = G.read_json_strict(out / "result.json")
            p5_evs = [e for e in res["answers"][0]["claims"][0]["evidence"] if e["paragraph_id"] == "P5"]
            self.assertEqual(len(p5_evs), 1)

    def test_51_suffix_question_id_matching(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p = pathlib.Path(td)
            inp, work, out = p / "in", p / "work", p / "out"
            inp.mkdir()
            case = G.read_json_strict(DEMO / "case.json")
            for i, q in enumerate(case["questions"], 1):
                q["question_id"] = f"C01-Q{i}"
            G.write_json_atomic(inp / "case.json", case)
            _run_cli(["prep", "--input", str(inp), "--work", str(work), "--out", str(out)])
            _run_cli(["read", "1", "--work", str(work)])
            for f in ("ans_1.json", "ans_2.json", "ans_3.json"):
                shutil.copy2(DEMO / f, work / "litqa" / f)
            r = _run_cli(["final", "--work", str(work), "--out", str(out), "--strict"])
            self.assertEqual(r.returncode, 0, r.stdout)
            res = G.read_json_strict(out / "result.json")
            self.assertEqual([a["question_id"] for a in res["answers"]], ["C01-Q1", "C01-Q2", "C01-Q3"])

    def test_52_four_way_basis_maps_to_strict_kind_and_auto_absence_basis(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            _, work, out = self._prep_demo(pathlib.Path(td))
            for f in ("ans_1.json", "ans_2.json", "ans_3.json"):
                shutil.copy2(DEMO / f, work / "litqa" / f)
            d3 = G.read_json_strict(work / "litqa" / "ans_3.json")
            d3["claims"][1].pop("basis", None)  # Absence Chinese text without basis -> reader_inference/inferred
            G.write_json_atomic(work / "litqa" / "ans_3.json", d3)
            _run_cli(["final", "--work", str(work), "--out", str(out), "--strict"])
            res = G.read_json_strict(out / "result.json")
            q1_c = res["answers"][0]["claims"]
            q2_c = res["answers"][1]["claims"]
            q3_c = res["answers"][2]["claims"]
            self.assertEqual((q1_c[0]["basis"], q1_c[0]["kind"]), ("measured", "reported"))
            self.assertEqual((q1_c[1]["basis"], q1_c[1]["kind"]), ("reader_inference", "inferred"))
            self.assertEqual((q1_c[2]["basis"], q1_c[2]["kind"]), ("author_interpretation", "reported"))
            self.assertEqual((q2_c[2]["basis"], q2_c[2]["kind"]), ("cited_prior_work", "reported"))
            self.assertEqual((q3_c[1]["basis"], q3_c[1]["kind"]), ("reader_inference", "inferred"))

    def test_53_cross_paragraph_id_autorepair_logged(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            _, work, out = self._prep_demo(pathlib.Path(td))
            for f in ("ans_1.json", "ans_2.json", "ans_3.json"):
                shutil.copy2(DEMO / f, work / "litqa" / f)
            d2 = G.read_json_strict(work / "litqa" / "ans_2.json")
            d2["claims"][2]["evidence"][0]["paragraph_id"] = "P1"  # Wrong ID; quote is in P6
            G.write_json_atomic(work / "litqa" / "ans_2.json", d2)
            r = _run_cli(["final", "--work", str(work), "--out", str(out), "--strict"])
            self.assertEqual(r.returncode, 0, r.stdout)
            chk = G.read_json_strict(out / "evidence_check.json")
            self.assertEqual(chk["stats"]["id_repaired"], 1)
            self.assertTrue(len(chk["repairs"]) >= 1)

    def test_54_fuzzy_quote_autorepair_and_numeric_guard(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            _, work, out = self._prep_demo(pathlib.Path(td))
            for f in ("ans_1.json", "ans_2.json", "ans_3.json"):
                shutil.copy2(DEMO / f, work / "litqa" / f)
            d1 = G.read_json_strict(work / "litqa" / "ans_1.json")
            d1["claims"][0]["evidence"][0]["quote"] = "Cross-flow nanofiltration performance was measured at 0.6 MPa transmembrane pressure, 25 °C, and pH 7.0 using 1000 mg/L Na2SO4 feed solution at a cross-flow velocity of 0.25 m/s"
            G.write_json_atomic(work / "litqa" / "ans_1.json", d1)
            r = _run_cli(["final", "--work", str(work), "--out", str(out), "--strict"])
            self.assertEqual(r.returncode, 0, r.stdout)
            chk = G.read_json_strict(out / "evidence_check.json")
            self.assertEqual(chk["stats"]["quote_repaired"], 1)

    def test_55_fabricated_quote_lowers_answered_to_partial(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            _, work, out = self._prep_demo(pathlib.Path(td))
            for f in ("ans_1.json", "ans_2.json", "ans_3.json"):
                shutil.copy2(DEMO / f, work / "litqa" / f)
            d1 = G.read_json_strict(work / "litqa" / "ans_1.json")
            d1["claims"][0]["evidence"][0]["quote"] = "Fabricated non-existent quote string."
            G.write_json_atomic(work / "litqa" / "ans_1.json", d1)
            _run_cli(["final", "--work", str(work), "--out", str(out)])
            res = G.read_json_strict(out / "result.json")
            self.assertEqual(res["answers"][0]["status"], "partial")
            self.assertEqual(res["status"], "partial")

    def test_56_missing_subpart_flagged_and_lowers_status(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            _, work, out = self._prep_demo(pathlib.Path(td))
            for f in ("ans_1.json", "ans_2.json", "ans_3.json"):
                shutil.copy2(DEMO / f, work / "litqa" / f)
            d2 = G.read_json_strict(work / "litqa" / "ans_2.json")
            d2["claims"] = [c for c in d2["claims"] if c.get("part") != "b"]
            G.write_json_atomic(work / "litqa" / "ans_2.json", d2)
            _run_cli(["final", "--work", str(work), "--out", str(out)])
            chk = G.read_json_strict(out / "evidence_check.json")
            self.assertTrue(any("PART Q2(b)" in p for p in chk["problems"]))
            res = G.read_json_strict(out / "result.json")
            self.assertEqual(res["answers"][1]["status"], "partial")

    def test_57_not_reported_regex_reexecuted_and_absence_hit_advisory(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            _, work, out = self._prep_demo(pathlib.Path(td))
            for f in ("ans_1.json", "ans_2.json", "ans_3.json"):
                shutil.copy2(DEMO / f, work / "litqa" / f)
            d3 = G.read_json_strict(work / "litqa" / "ans_3.json")
            d3["not_reported"][0]["searched"] = "Na2SO4"
            G.write_json_atomic(work / "litqa" / "ans_3.json", d3)
            _run_cli(["final", "--work", str(work), "--out", str(out)])
            res = G.read_json_strict(out / "result.json")
            self.assertIn("P2", res["answers"][2]["not_reported"][0]["search_hits"])
            chk = G.read_json_strict(out / "evidence_check.json")
            self.assertTrue(any("ABSENCE_HIT" in a for a in chk["advisories"]))

    def test_58_dual_side_conflicts_verified_and_repaired(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            _, work, out = self._prep_demo(pathlib.Path(td))
            for f in ("ans_1.json", "ans_2.json", "ans_3.json"):
                shutil.copy2(DEMO / f, work / "litqa" / f)
            d2 = G.read_json_strict(work / "litqa" / "ans_2.json")
            d2["conflicts"][0]["a"]["paragraph_id"] = "P2"  # Wrong ID; should repair back to P1
            G.write_json_atomic(work / "litqa" / "ans_2.json", d2)
            _run_cli(["final", "--work", str(work), "--out", str(out), "--strict"])
            res = G.read_json_strict(out / "result.json")
            cf = res["answers"][1]["conflicts"][0]
            self.assertEqual(cf["a"]["paragraph_id"], "P1")
            self.assertEqual(cf["a"]["verified"], "verbatim_id_repaired")
            self.assertEqual(cf["b"]["verified"], "verbatim")

    def test_59_table_footnote_and_erratum_pair_advisory(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            _, work, out = self._prep_demo(pathlib.Path(td))
            for f in ("ans_1.json", "ans_2.json", "ans_3.json"):
                shutil.copy2(DEMO / f, work / "litqa" / f)
            d1 = G.read_json_strict(work / "litqa" / "ans_1.json")
            d1["claims"][0]["refs"] = []  # Drop linked footnote P5 while keeping Table 1 P4
            d1["claims"][0]["text"] = "在 0.6 MPa、25 °C、pH 7.0、1000 mg/L Na2SO4、0.25 m/s 下，原始 PA 为 8.0 ± 0.4，0.05 wt% GO-PA 为 12.4 ± 0.5 LMH/bar。"
            G.write_json_atomic(work / "litqa" / "ans_1.json", d1)
            _run_cli(["final", "--work", str(work), "--out", str(out)])
            chk = G.read_json_strict(out / "evidence_check.json")
            self.assertTrue(any("PAIR Q1" in a and "P5" in a for a in chk["advisories"]))

    def test_60_quote_level_number_blocks_with_hint_and_opt_in_heals(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            _, work, out = self._prep_demo(pathlib.Path(td))
            for f in ("ans_1.json", "ans_2.json", "ans_3.json"):
                shutil.copy2(DEMO / f, work / "litqa" / f)
            d1 = G.read_json_strict(work / "litqa" / "ans_1.json")
            # Shorten P2 quote to omit 1000 while P2 paragraph still contains 1000
            d1["claims"][0]["evidence"][0]["quote"] = "evaluated at 0.6 MPa transmembrane pressure, 25 °C, and pH 7.0"
            G.write_json_atomic(work / "litqa" / "ans_1.json", d1)
            # Default final hard-blocks on QUOTE and prints verbatim hint
            r = _run_cli(["final", "--work", str(work), "--out", str(out), "--strict"])
            self.assertEqual(r.returncode, 1)
            self.assertIn("QUOTE Q1-C1", r.stdout)
            self.assertIn("hint in P2:", r.stdout)
            chk = G.read_json_strict(out / "evidence_check.json")
            self.assertEqual(chk["stats"]["numbers_untraced"], 0)
            self.assertGreaterEqual(chk["stats"]["numbers_quote_missing"], 1)
            # Opt-in --auto-quote deterministically heals
            r_heal = _run_cli(["final", "--work", str(work), "--out", str(out), "--strict", "--auto-quote"])
            self.assertEqual(r_heal.returncode, 0, r_heal.stdout)
            chk_h = G.read_json_strict(out / "evidence_check.json")
            self.assertGreaterEqual(chk_h["stats"]["quote_auto_attached"], 1)

    def test_61_five_deliverables_written_atomically_no_stray_scripts(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p = pathlib.Path(td)
            _, work, out = self._prep_demo(p)
            for f in ("ans_1.json", "ans_2.json", "ans_3.json"):
                shutil.copy2(DEMO / f, work / "litqa" / f)
            r = _run_cli(["final", "--work", str(work), "--out", str(out), "--strict"])
            self.assertEqual(r.returncode, 0, r.stdout)
            for fname in ("result.json", "answers.md", "evidence_check.json", "evidence-links.csv"):
                self.assertTrue((out / fname).is_file(), f"missing {fname}")
            self.assertFalse((out / "verify_qa.py").exists(), "no stray .py scripts in output dir")
            self.assertTrue((p / "answers.json").is_file(), "missing legacy answers.json")
            # Check CSV integrity and paper_id presence
            rows = list(csv.DictReader((out / "evidence-links.csv").read_text(encoding="utf-8").splitlines()))
            self.assertGreaterEqual(len(rows), 10)
            self.assertTrue(all(row["paper_id"] == "SYNTH-2026-GOPA-001" for row in rows))
            # Independent check subcommand passes
            rc = _run_cli(["check", "--work", str(work), "--out", str(out)])
            self.assertEqual(rc.returncode, 0, rc.stdout + rc.stderr)
            self.assertIn("errors=0", rc.stdout)

    def test_62_default_nonblocking_rc0_vs_strict_rc1(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            _, work, out = self._prep_demo(pathlib.Path(td))
            # Leave drafts missing -> default returns 0 (non-blocking), --strict returns 1
            r_def = _run_cli(["final", "--work", str(work), "--out", str(out)])
            r_str = _run_cli(["final", "--work", str(work), "--out", str(out), "--strict"])
            self.assertEqual(r_def.returncode, 0)
            self.assertEqual(r_str.returncode, 1)


class TestPackageHygieneAndSuites(unittest.TestCase):
    def test_63_minimal_example_end_to_end_strict_pass(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p = pathlib.Path(td)
            inp, work, out = p / "in", p / "work", p / "out"
            inp.mkdir()
            shutil.copy2(DEMO / "case.json", inp / "case.json")
            _run_cli(["prep", "--input", str(inp), "--work", str(work), "--out", str(out)])
            _run_cli(["read", "1", "--work", str(work)])
            for f in ("ans_1.json", "ans_2.json", "ans_3.json"):
                shutil.copy2(DEMO / f, work / "litqa" / f)
            r = _run_cli(["final", "--work", str(work), "--out", str(out), "--strict"])
            self.assertEqual(r.returncode, 0, r.stdout)
            rc = _run_cli(["check", "--work", str(work), "--out", str(out)])
            self.assertEqual(rc.returncode, 0, rc.stdout)

    def test_64_ablation_suite_18_of_18_pass(self) -> None:
        r = subprocess.run(
            [sys.executable, str(ROOT / "benchmarks" / "run_ablation.py")],
            capture_output=True, text=True, encoding="utf-8",
        )
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("18/18 probes PASS", r.stdout)

    def test_65_skill_md_frontmatter_mount_glob_and_lean_size(self) -> None:
        txt = (ROOT / "SKILL.md").read_text(encoding="utf-8")
        self.assertTrue(txt.startswith("---\n"))
        self.assertIn("name: literature-qa", txt)
        self.assertIn('version: "5.1.2"', txt)
        self.assertIn("/skills/*/scripts/litqa.py", txt)
        self.assertIn("/app/output/result.json", txt)
        self.assertIn("insufficient_evidence", txt)
        # Strictly <= 7000 UTF-8 bytes so dsh 8192-byte pruner NEVER truncates <skill_content>
        self.assertLessEqual(len(txt.encode("utf-8")), 7000)

    def test_66_github_url_txt_valid_public_https(self) -> None:
        lines = [ln.strip() for ln in (ROOT / "GITHUB_URL.txt").read_text(encoding="utf-8").splitlines() if ln.strip()]
        self.assertEqual(len(lines), 1)
        self.assertTrue(lines[0].startswith("https://github.com/"))
        self.assertIn("literature-qa-skill", lines[0])

    def test_67_all_submission_files_utf8_lf_zero_pycache_zero_secrets(self) -> None:
        secret_re = re.compile(r"(?:ghp_[A-Za-z0-9]{20,}|sk-[A-Za-z0-9]{20,}|BEGIN (?:RSA|OPENSSH) PRIVATE KEY)")
        files = [f for f in ROOT.rglob("*") if f.is_file()]
        self.assertGreaterEqual(len(files), 15)
        self.assertLessEqual(len(files), 30)
        for f in files:
            self.assertNotIn("__pycache__", f.parts)
            self.assertNotEqual(f.suffix, ".pyc")
            raw = f.read_bytes()
            self.assertNotIn(b"\r\n", raw, f"CRLF found in {f.relative_to(ROOT)}")
            txt = raw.decode("utf-8")
            self.assertIsNone(secret_re.search(txt), f"secret pattern in {f.relative_to(ROOT)}")

    def test_68_check_subcommand_catches_tampered_result_json(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p = pathlib.Path(td)
            inp, work, out = p / "in", p / "work", p / "out"
            inp.mkdir()
            shutil.copy2(DEMO / "case.json", inp / "case.json")
            _run_cli(["prep", "--input", str(inp), "--work", str(work), "--out", str(out)])
            _run_cli(["read", "1", "--work", str(work)])
            for f in ("ans_1.json", "ans_2.json", "ans_3.json"):
                shutil.copy2(DEMO / f, work / "litqa" / f)
            _run_cli(["final", "--work", str(work), "--out", str(out), "--strict"])
            res = G.read_json_strict(out / "result.json")
            res["answers"][0]["claims"][0]["evidence"][0]["quote"] = "Tampered post-final quote."
            G.write_json_atomic(out / "result.json", res)
            rc = _run_cli(["check", "--work", str(work), "--out", str(out)])
            self.assertEqual(rc.returncode, 1)
            self.assertIn("CHECK FAIL", rc.stdout)

    def test_69_multiplier_unit_sentence_end_and_zh_counter_zero_fp(self) -> None:
        src = "FlexKV (8x) achieves 2.22x speedup at 32k context and 4.1 ms/doc at batch size 8."
        bank = G.source_number_bank(src)
        for expected in ("8", "2.22", "32", "4.1"):
            self.assertIn(expected, bank)
        claim_ok = "在 32k 上下文下对比了 3 种方案，FlexKV (8×) 在 batch size 8 下实现 2.22 倍加速（4.1 ms/doc）。"
        nums_ok = G.extract_claim_numbers_zero_fp(claim_ok)
        self.assertNotIn("3", nums_ok)
        for n in nums_ok:
            self.assertTrue(G.claim_number_matches_bank(n, claim_ok, bank), f"false positive on {n}")
        # Genuine hallucination (16x) MUST still be caught
        claim_bad = "FlexKV (16×) 在 batch size 8 下实现 2.22 倍加速。"
        nums_bad = G.extract_claim_numbers_zero_fp(claim_bad)
        self.assertIn("16", nums_bad)
        self.assertFalse(G.claim_number_matches_bank("16", claim_bad, bank))

    def test_70_60kb_paper_five_fuzzy_quotes_final_fast(self) -> None:
        import time

        with tempfile.TemporaryDirectory() as td:
            p = pathlib.Path(td)
            inp, work, out = p / "in", p / "work", p / "out"
            inp.mkdir()
            paras = []
            for i in range(1, 51):
                paras.append({
                    "paragraph_id": f"P{i:02d}",
                    "section": "Results",
                    "text": (
                        f"Paragraph {i:02d} reports crystalline sample S-{i} measured at {100 + i}.5 K under vacuum "
                        + "with repeatable synchrotron X-ray diffraction characterization across independent batches. " * 10
                    ),
                })
            case = {
                "case_id": "perf-60kb",
                "paper_id": "PERF-60KB",
                "paragraphs": paras,
                "questions": [{"question_id": "Q1", "question": "报告关键实测温度？"}],
            }
            G.write_json_atomic(inp / "case.json", case)
            _run_cli(["prep", "--input", str(inp), "--work", str(work), "--out", str(out)])
            # 5 slightly drifted quotes requiring L5 fuzzy snap on 50-paragraph 60 KB paper
            claims = []
            for idx_p in (5, 15, 25, 35, 45):
                claims.append({
                    "part": "a",
                    "text": f"样本 S-{idx_p} 实测温度为 {100 + idx_p}.5 K。",
                    "basis": "measured",
                    "evidence": [{
                        "paragraph_id": f"P{idx_p:02d}",
                        "quote": f"Paragraph {idx_p:02d} report crystalline sample S-{idx_p} measured at {100 + idx_p}.5 K under vacum",
                    }],
                })
            G.write_json_atomic(work / "litqa" / "ans_1.json", {
                "question_id": "Q1", "status": "answered", "answer": "已汇报 5 个样本温度。", "claims": claims,
            })
            t0 = time.monotonic()
            r = _run_cli(["final", "--work", str(work), "--out", str(out), "--strict"])
            dt = time.monotonic() - t0
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertLess(dt, 3.0, f"final on 60 KB w/ 5 fuzzy quotes too slow: {dt:.2f}s")

    def test_71_subquestion_splitter_ignores_citation_years(self) -> None:
        parts = L._split_question_parts(
            "论文如何对比 Chen et al. (2023) 与 Alvarez et al. (2024) 的基线；论文是否报告墙插功耗？"
        )
        self.assertEqual(len(parts), 2)
        self.assertIn("Chen et al. (2023)", parts[0]["text"])
        self.assertIn("Alvarez et al. (2024)", parts[0]["text"])
        self.assertIn("墙插功耗", parts[1]["text"])

    def test_72_watchlist_excludes_narrative_table_links_and_retraction_boilerplate(self) -> None:
        paras = [
            {"id": "P10", "section": "Methods", "role": "methods", "kind": "paragraph",
             "text": "During corpus filtering, errata and retraction notices were removed before annotation."},
            {"id": "P20", "section": "Results", "role": "results", "kind": "paragraph",
             "text": "As shown in Table 1, our model outperforms baselines across three runs (n = 3)."},
            {"id": "P23", "section": "Results", "role": "results", "kind": "table",
             "text": "Table 1. Benchmark summary.\nModel | F1\nOurs | 0.872"},
            {"id": "P24", "section": "Results", "role": "results", "kind": "footnote",
             "text": "Table 1 note: Values are mean ± SD across n = 3 seeds."},
        ]
        wl = L._detect_watchlist(paras)
        self.assertEqual(wl["errata_pids"], [])
        self.assertEqual(wl["table_note_links"].get("P23"), ["P24"])

    def test_73_material_files_includes_both_case_json_and_companion(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p = pathlib.Path(td)
            inp, work, out = p / "in", p / "work", p / "out"
            inp.mkdir()
            case = {
                "case_id": "dual-mat",
                "paper_id": "DUAL-MAT",
                "paragraph_manifest": ["P1", "S1"],
                "paragraphs": [{"paragraph_id": "P1", "section": "Abstract", "text": "Main text 12.5 MPa."}],
                "questions": [{"question_id": "Q1", "question": "报告强度？"}],
            }
            G.write_json_atomic(inp / "case.json", case)
            G.write_text_atomic(inp / "supplement.md", "[S1] Companion note 14.0 MPa.\n")
            _run_cli(["prep", "--input", str(inp), "--work", str(work), "--out", str(out)])
            idx = G.read_json_strict(work / "litqa" / "index.json")
            self.assertIn("case.json", idx["material_files"])
            self.assertIn("supplement.md", idx["material_files"])

    def test_74_final_stdout_clean_done_with_zero_problems_and_zero_advisories(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p = pathlib.Path(td)
            inp, work, out = p / "in", p / "work", p / "out"
            inp.mkdir()
            shutil.copy2(DEMO / "case.json", inp / "case.json")
            _run_cli(["prep", "--input", str(inp), "--work", str(work), "--out", str(out)])
            _run_cli(["read", "1", "--work", str(work)])
            for f in ("ans_1.json", "ans_2.json", "ans_3.json"):
                shutil.copy2(DEMO / f, work / "litqa" / f)
            r = _run_cli(["final", "--work", str(work), "--out", str(out), "--strict"])
            self.assertEqual(r.returncode, 0, r.stdout)
            self.assertIn("DONE", r.stdout)
            chk = G.read_json_strict(out / "evidence_check.json")
            self.assertEqual(chk["problems"], [])
            self.assertEqual(chk["advisories"], [])

    def test_76_absence_hit_ignores_limitation_only_match(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p = pathlib.Path(td)
            inp, work, out = p / "in", p / "work", p / "out"
            inp.mkdir()
            case = {
                "case_id": "lim-abs",
                "paper_id": "LIM-ABS",
                "paragraphs": [
                    {"paragraph_id": "P1", "section": "Results", "text": "Model achieves 92.5% accuracy on TestSet."},
                    {"paragraph_id": "L1", "section": "Limitations", "text": "GPU power draw (Joules/token) was not measured in this study."},
                ],
                "questions": [{"question_id": "Q1", "question": "准确率是多少？论文是否报告 Joules/token 能耗？"}],
            }
            G.write_json_atomic(inp / "case.json", case)
            _run_cli(["prep", "--input", str(inp), "--work", str(work), "--out", str(out)])
            _run_cli(["read", "1", "--work", str(work)])
            G.write_json_atomic(work / "litqa" / "ans_1.json", {
                "question_id": "Q1",
                "status": "partial",
                "answer": "(a) 92.5%；(b) L1 明确未测量 Joules/token。",
                "claims": [
                    {"part": "a", "text": "模型准确率为 92.5%。", "basis": "measured", "evidence": [{"paragraph_id": "P1", "quote": "Model achieves 92.5% accuracy on TestSet."}]},
                    {"part": "b", "text": "原文明确未测量 GPU 功耗与 Joules/token 能耗。", "basis": "measured", "evidence": [{"paragraph_id": "L1", "quote": "GPU power draw (Joules/token) was not measured in this study."}]},
                ],
                "not_reported": [{"part": "b", "item": "Joules/token 能耗", "searched": "Joules/token|power draw"}],
                "unanswered_parts": [{"part": "b", "text": "Joules/token 能耗数值", "reason": "L1 明确未测量"}],
            })
            r = _run_cli(["final", "--work", str(work), "--out", str(out), "--strict"])
            self.assertEqual(r.returncode, 0, r.stdout)
            chk = G.read_json_strict(out / "evidence_check.json")
            self.assertEqual(chk["advisories"], [], f"unexpected limitation-only ABSENCE_HIT: {chk['advisories']}")
            res = G.read_json_strict(out / "result.json")
            self.assertEqual(res["answers"][0]["not_reported"][0]["search_hits"], ["L1"])

    def test_75_chinese_chunks_strictly_under_7600_utf8_bytes(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p = pathlib.Path(td)
            inp, work, out = p / "in", p / "work", p / "out"
            inp.mkdir()
            paras = [
                {"paragraph_id": f"P{i:02d}", "section": "实验结果",
                 "text": f"段落{i}：在高温高压水热条件下合成催化剂样品并测试降解效率与动力学常数。" * 20}
                for i in range(1, 21)
            ]
            G.write_json_atomic(inp / "case.json", {
                "case_id": "zh-bytes", "paper_id": "ZH-BYTES",
                "paragraphs": paras, "questions": [{"question_id": "Q1", "question": "总结结果？"}],
            })
            _run_cli(["prep", "--input", str(inp), "--work", str(work), "--out", str(out)])
            idx = G.read_json_strict(work / "litqa" / "index.json")
            for ci in range(1, len(idx["chunks"]) + 1):
                rr = _run_cli(["read", str(ci), "--work", str(work)])
                self.assertEqual(rr.returncode, 0)
                self.assertLessEqual(len(rr.stdout.encode("utf-8")), 7600, f"zh chunk {ci} exceeded 7600 UTF-8 bytes")

    def test_77_l2_unicode_length_changing_lower_still_verbatim(self) -> None:
        # Turkish dotted capital I (\u0130) expands length under .lower(); L2 must still verify verbatim
        src = "Author \u0130brahim measured thermal conductivity of 14.8 W/mK at 300 K."
        r = G.ground_quote_fast_verbatim("thermal conductivity of 14.8 W/mK at 300 K", src)
        self.assertTrue(r["matched"])
        self.assertEqual(r["verified"], "verbatim")
        self.assertIn(r["level"], ("L1_exact", "L2_norm"))
        # Case-differing quote with \u0130 present in same paragraph hits L2 path
        r2 = G.ground_quote_fast_verbatim("Thermal Conductivity of 14.8 W/mK at 300 K", src)
        self.assertTrue(r2["matched"])
        self.assertEqual(r2["verified"], "verbatim")
        self.assertEqual(r2["level"], "L2_norm")

    def test_78_fuzzy_snap_preserves_decimal_boundary_and_rechecks_verbatim(self) -> None:
        src = "The catalytic efficiency reached 92.4% at 60 min under visible-light irradiation."
        r = G.ground_quote_in_paragraph("catalytic efficiency reache 92.4% at 60 min under visible-light", src)
        self.assertTrue(r["matched"])
        self.assertEqual(r["level"], "L5_fuzzy")
        # Snapped quote must re-verify cleanly as verbatim L1/L2
        rechk = G.ground_quote_fast_verbatim(r["quote"], src)
        self.assertTrue(rechk["matched"], f"snapped quote failed verbatim re-check: {r['quote']!r}")

    def test_79_absence_hit_ignores_already_cited_body_paragraph(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p = pathlib.Path(td)
            inp, work, out = p / "in", p / "work", p / "out"
            inp.mkdir()
            case = {
                "case_id": "cited-abs",
                "paper_id": "CITED-ABS",
                "paragraphs": [
                    {"paragraph_id": "P1", "section": "Results", "text": "Model accuracy is 91.2% on benchmark A."},
                    {"paragraph_id": "P2", "section": "Methods", "text": "Elevated-temperature testing at 400 C was outside scope and not performed."},
                ],
                "questions": [{"question_id": "Q1", "question": "准确率是多少？400 C 下表现如何？"}],
            }
            G.write_json_atomic(inp / "case.json", case)
            _run_cli(["prep", "--input", str(inp), "--work", str(work), "--out", str(out)])
            _run_cli(["read", "1", "--work", str(work)])
            G.write_json_atomic(work / "litqa" / "ans_1.json", {
                "question_id": "Q1",
                "status": "partial",
                "answer": "(a) 91.2%；(b) P2 说明 400 C 未测试。",
                "claims": [
                    {"part": "a", "text": "模型准确率为 91.2%。", "basis": "measured", "evidence": [{"paragraph_id": "P1", "quote": "Model accuracy is 91.2% on benchmark A."}]},
                    {"part": "b", "text": "方法段说明 400 C 高温测试超出范围未开展。", "basis": "author_interpretation", "evidence": [{"paragraph_id": "P2", "quote": "Elevated-temperature testing at 400 C was outside scope and not performed."}]},
                ],
                "not_reported": [{"part": "b", "item": "400 C 测试数据", "searched": "400 C|elevated-temperature"}],
                "unanswered_parts": [{"part": "b", "text": "400 C 性能数值", "reason": "P2 明确未开展"}],
            })
            r = _run_cli(["final", "--work", str(work), "--out", str(out), "--strict"])
            self.assertEqual(r.returncode, 0, r.stdout)
            chk = G.read_json_strict(out / "evidence_check.json")
            self.assertEqual(chk["advisories"], [], f"already-cited body paragraph triggered ABSENCE_HIT: {chk['advisories']}")

    def test_80_inferred_calculation_without_evidence_blocked_by_noevidence(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p = pathlib.Path(td)
            inp, work, out = p / "in", p / "work", p / "out"
            inp.mkdir()
            case = {
                "case_id": "inf-noev",
                "paper_id": "INF-NOEV",
                "paragraphs": [{"paragraph_id": "P1", "section": "Results", "text": "Baseline is 40.0 ms and new method is 18.0 ms."}],
                "questions": [{"question_id": "Q1", "question": "计算延迟降幅？"}],
            }
            G.write_json_atomic(inp / "case.json", case)
            _run_cli(["prep", "--input", str(inp), "--work", str(work), "--out", str(out)])
            _run_cli(["read", "1", "--work", str(work)])
            G.write_json_atomic(work / "litqa" / "ans_1.json", {
                "question_id": "Q1",
                "status": "answered",
                "answer": "延迟降低 55.0%。",
                "claims": [
                    {"part": "a", "text": "经计算延迟降低 55.0%（22.0/40.0）。", "basis": "reader_inference", "evidence": []},
                ],
            })
            r = _run_cli(["final", "--work", str(work), "--out", str(out)])
            self.assertEqual(r.returncode, 0)
            chk = G.read_json_strict(out / "evidence_check.json")
            self.assertTrue(any("NOEVIDENCE Q1-C1" in pr for pr in chk["problems"]), chk["problems"])

    def test_81_superscript_and_latex_lossless_source_slice(self) -> None:
        src = "The active area was 0.08 cm² and mobility reached 1.4 × 10⁻³ cm² V⁻¹ s⁻¹."
        r1 = G.ground_quote_in_paragraph("The active area was 0.08 cm^2", src)
        self.assertTrue(r1["matched"] and r1["verified"] == "verbatim" and "0.08 cm²" in r1["quote"])
        r2 = G.ground_quote_in_paragraph("mobility reached 1.4 \\times 10^-3 cm^2 V^-1 s^-1", src)
        self.assertTrue(r2["matched"] and r2["verified"] == "verbatim" and "10⁻³" in r2["quote"])

    def test_82_sentence_end_period_allowed_but_decimal_prefix_blocked(self) -> None:
        self.assertTrue(G.ground_quote_fast_verbatim("was 12", "value was 12.")["matched"])
        self.assertFalse(G.ground_quote_fast_verbatim("was 12", "value was 12.5 mg/L")["matched"])

    def test_83_multiline_indent1_result_json_even_over_90kb_with_flat_claims_evidence(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p = pathlib.Path(td)
            inp, work, out = p / "in", p / "work", p / "out"
            inp.mkdir()
            case = json.loads((DEMO / "case.json").read_text(encoding="utf-8"))
            # Add a long paragraph so result.json exceeds 95 KB if uncompacted
            long_body = "Repeated benchmark calibration note with fixed value 12.4 LMH/bar across batches. " * 25
            case["paragraphs"].append({"paragraph_id": "P9", "section": "Appendix", "text": long_body})
            G.write_json_atomic(inp / "case.json", case)
            _run_cli(["prep", "--input", str(inp), "--work", str(work), "--out", str(out)])
            _run_cli(["read", "1", "--work", str(work)])
            for f in ("ans_1.json", "ans_2.json", "ans_3.json"):
                shutil.copy2(DEMO / f, work / "litqa" / f)
            d1 = G.read_json_strict(work / "litqa" / "ans_1.json")
            # Duplicate 60 valid claims so serialized result.json > 95 KB
            base_c = d1["claims"][0]
            d1["claims"] = d1["claims"] + [dict(base_c) for _ in range(60)]
            G.write_json_atomic(work / "litqa" / "ans_1.json", d1)
            rf = _run_cli(["final", "--work", str(work), "--out", str(out), "--strict"])
            self.assertEqual(rf.returncode, 0, rf.stdout)
            raw = (out / "result.json").read_text(encoding="utf-8")
            self.assertGreater(len(raw.encode("utf-8")), 90000)
            self.assertGreater(len(raw.splitlines()), 1000, "result.json must ALWAYS stay clean multi-line indent=1")
            res = json.loads(raw)
            # Top-level flat_claims preserves full verbatim evidence[] alongside location[]
            self.assertTrue(res["claims"])
            self.assertIn("evidence", res["claims"][0])
            self.assertTrue(res["claims"][0]["evidence"])
            self.assertIn("location", res["claims"][0])
            # Full verbatim evidence also intact in answers[].claims[].evidence[]
            self.assertTrue(res["answers"][0]["claims"][0]["evidence"])

    def test_84_adaptive_pace_compact_vs_long_paper_digest(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p = pathlib.Path(td)
            # Compact case (1 chunk)
            inp1, work1, out1 = p / "in1", p / "work1", p / "out1"
            inp1.mkdir()
            shutil.copy2(DEMO / "case.json", inp1 / "case.json")
            r1 = _run_cli(["prep", "--input", str(inp1), "--work", str(work1), "--out", str(out1)])
            self.assertEqual(r1.returncode, 0, r1.stderr)
            self.assertIn("PACE: compact paper", r1.stdout)
            # Long case (> 4 chunks)
            inp2, work2, out2 = p / "in2", p / "work2", p / "out2"
            inp2.mkdir()
            paras = [
                {"paragraph_id": f"P{i:02d}", "section": "Results",
                 "text": f"Paragraph {i:02d}: " + ("Detailed experimental observation with numeric value 12.5 MPa. " * 22)}
                for i in range(1, 35)
            ]
            G.write_json_atomic(inp2 / "case.json", {
                "case_id": "long-pace", "paper_id": "LONG-PACE", "paragraphs": paras,
                "questions": [{"question_id": "Q1", "question": "总结结果？"}],
            })
            r2 = _run_cli(["prep", "--input", str(inp2), "--work", str(work2), "--out", str(out2)])
            self.assertEqual(r2.returncode, 0, r2.stderr)
            self.assertIn("PACE: long paper", r2.stdout)

    def test_85_patch_json_non_destructive_claim_override(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p = pathlib.Path(td)
            inp, work, out = p / "in", p / "work", p / "out"
            inp.mkdir()
            shutil.copy2(DEMO / "case.json", inp / "case.json")
            _run_cli(["prep", "--input", str(inp), "--work", str(work), "--out", str(out)])
            _run_cli(["read", "1", "--work", str(work)])
            for f in ("ans_1.json", "ans_2.json", "ans_3.json"):
                shutil.copy2(DEMO / f, work / "litqa" / f)
            # Break Q1-C1 quote in ans_1.json, then repair via tiny patch_1.json
            d1 = G.read_json_strict(work / "litqa" / "ans_1.json")
            orig_ev = d1["claims"][0]["evidence"]
            d1["claims"][0]["evidence"] = [{"paragraph_id": "P2", "quote": "fabricated broken quote"}]
            G.write_json_atomic(work / "litqa" / "ans_1.json", d1)
            G.write_json_atomic(work / "litqa" / "patch_1.json", {
                "question_id": "Q1",
                "replace_claims": {"Q1-C1": {"evidence": orig_ev}},
            })
            rf = _run_cli(["final", "--work", str(work), "--out", str(out), "--strict"])
            self.assertEqual(rf.returncode, 0, rf.stdout)

    def test_86_five_radars_and_lost_equation_without_noisy_radars(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p = pathlib.Path(td)
            inp, work, out = p / "in", p / "work", p / "out"
            inp.mkdir()
            case = {
                "case_id": "radar5",
                "paper_id": "RADAR5",
                "paragraphs": [
                    {"paragraph_id": "P1", "section": "Abstract", "text": "In N = 120 patients, treatment significantly improved survival (p < 0.01)."},
                    {"paragraph_id": "P2", "section": "Methods", "text": "We enrolled N = 95 patients. Deep Spectral Analysis (DSA) was used. Eq. (1):"},
                    {"paragraph_id": "P3", "section": "Results", "text": "Response occurred in 12/50 (35.0%) cases; hazard ratio was 1.85 (95% CI: 0.90-1.40), p = 0.24."},
                ],
                "questions": [{"question_id": "Q1", "question": "汇总结果。"}],
            }
            G.write_json_atomic(inp / "case.json", case)
            rp = _run_cli(["prep", "--input", str(inp), "--work", str(work), "--out", str(out)])
            self.assertEqual(rp.returncode, 0, rp.stderr)
            self.assertIn("ORPHAN_NUMBERS", rp.stdout)
            self.assertIn("material_limit:", rp.stdout)
            # Low-SNR noisy radars intentionally removed in v5.0.0
            for noisy in ("KN_PCT_MISMATCH", "CI_STAT_ANOMALY", "CROSS_SECTION_DIFF", "ACRONYM_CONFLICT"):
                self.assertNotIn(noisy, rp.stdout)
            rs = _run_cli(["scan", "lost_equations", "--work", str(work)])
            self.assertEqual(rs.returncode, 0)
            self.assertIn("P2", rs.stdout)

    def test_87_placeholder_blocked_but_quote_exempt(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p = pathlib.Path(td)
            inp, work, out = p / "in", p / "work", p / "out"
            inp.mkdir()
            case = {
                "case_id": "ph-test",
                "paper_id": "PH-TEST",
                "paragraphs": [{"paragraph_id": "P1", "section": "Results", "text": "Original log noted TODO marker inside raw appendix."}],
                "questions": [{"question_id": "Q1", "question": "报告日志内容？"}],
            }
            G.write_json_atomic(inp / "case.json", case)
            _run_cli(["prep", "--input", str(inp), "--work", str(work), "--out", str(out)])
            _run_cli(["read", "1", "--work", str(work)])
            G.write_json_atomic(work / "litqa" / "ans_1.json", {
                "question_id": "Q1", "status": "answered", "answer": "原始附录包含日志标记。",
                "claims": [{"part": "a", "text": "原文记录了原始附录标记。", "basis": "measured",
                            "evidence": [{"paragraph_id": "P1", "quote": "Original log noted TODO marker inside raw appendix."}]}],
            })
            r_ok = _run_cli(["final", "--work", str(work), "--out", str(out), "--strict"])
            self.assertEqual(r_ok.returncode, 0, r_ok.stdout)
            # Now put TBD in answer text -> must block
            d1 = G.read_json_strict(work / "litqa" / "ans_1.json")
            d1["answer"] = "TBD"
            G.write_json_atomic(work / "litqa" / "ans_1.json", d1)
            r_bad = _run_cli(["final", "--work", str(work), "--out", str(out), "--strict"])
            self.assertEqual(r_bad.returncode, 1)
            self.assertIn("PLACEHOLDER", r_bad.stdout)

    def test_88_attribution_and_absence_unsearched_advisories(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p = pathlib.Path(td)
            inp, work, out = p / "in", p / "work", p / "out"
            inp.mkdir()
            case = {
                "case_id": "attr-test",
                "paper_id": "ATTR-TEST",
                "paragraphs": [
                    {"paragraph_id": "P1", "section": "Introduction", "text": "Smith et al. reported an efficiency of 21.5% in prior studies."},
                    {"paragraph_id": "P2", "section": "Results", "text": "Device efficiency reached 23.0% under 1 sun."},
                ],
                "questions": [{"question_id": "Q1", "question": "汇报效率与毒理数据。"}],
            }
            G.write_json_atomic(inp / "case.json", case)
            _run_cli(["prep", "--input", str(inp), "--work", str(work), "--out", str(out)])
            _run_cli(["read", "1", "--work", str(work)])
            G.write_json_atomic(work / "litqa" / "ans_1.json", {
                "question_id": "Q1", "status": "answered", "answer": "效率 21.5%，毒理未报告。",
                "claims": [
                    {"part": "a", "text": "效率为 21.5%。", "basis": "measured",
                     "evidence": [{"paragraph_id": "P1", "quote": "Smith et al. reported an efficiency of 21.5% in prior studies."}]},
                    {"part": "b", "text": "毒理数据未报告。", "basis": "reader_inference",
                     "evidence": [{"paragraph_id": "P2", "quote": "Device efficiency reached 23.0% under 1 sun."}]},
                ],
            })
            _run_cli(["final", "--work", str(work), "--out", str(out)])
            chk = G.read_json_strict(out / "evidence_check.json")
            self.assertTrue(any("ATTRIBUTION Q1-C1" in a for a in chk["advisories"]), chk["advisories"])
            self.assertTrue(any("ABSENCE_UNSEARCHED Q1-C2" in a for a in chk["advisories"]), chk["advisories"])

    def test_89_incremental_progress_output_on_partial_drafts(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p = pathlib.Path(td)
            inp, work, out = p / "in", p / "work", p / "out"
            inp.mkdir()
            shutil.copy2(DEMO / "case.json", inp / "case.json")
            _run_cli(["prep", "--input", str(inp), "--work", str(work), "--out", str(out)])
            _run_cli(["read", "1", "--work", str(work)])
            shutil.copy2(DEMO / "ans_1.json", work / "litqa" / "ans_1.json")
            r = _run_cli(["final", "--work", str(work), "--out", str(out)])
            self.assertEqual(r.returncode, 0)
            self.assertIn("PROGRESS 1/3 drafted & CLEAN!", r.stdout)

    def test_90_pace_gate_blocks_read_at_420s_when_zero_drafts(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p = pathlib.Path(td)
            inp, work, out = p / "in", p / "work", p / "out"
            inp.mkdir()
            shutil.copy2(DEMO / "case.json", inp / "case.json")
            _run_cli(["prep", "--input", str(inp), "--work", str(work), "--out", str(out)])
            # Simulate 450s elapsed with 0 drafts
            import time as _t
            G.write_json_atomic(work / "litqa" / "t0.json", {"t0": _t.time() - 450})
            r = _run_cli(["read", "1", "--work", str(work)])
            self.assertIn("PACE BLOCK", r.stdout)
            # --force overrides when needed
            rf = _run_cli(["read", "1", "--force", "--work", str(work)])
            self.assertIn("chunk 1/", rf.stdout)

    def test_91_monotonic_guard_preserves_clean_output_on_broken_draft(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p = pathlib.Path(td)
            inp, work, out = p / "in", p / "work", p / "out"
            inp.mkdir()
            shutil.copy2(DEMO / "case.json", inp / "case.json")
            _run_cli(["prep", "--input", str(inp), "--work", str(work), "--out", str(out)])
            _run_cli(["read", "1", "--work", str(work)])
            for f in ("ans_1.json", "ans_2.json", "ans_3.json"):
                shutil.copy2(DEMO / f, work / "litqa" / f)
            r1 = _run_cli(["final", "--work", str(work), "--out", str(out), "--strict"])
            self.assertEqual(r1.returncode, 0)
            snap = (out / "result.json").read_text(encoding="utf-8")
            (work / "litqa" / "ans_3.json").write_text("{corrupt", encoding="utf-8")
            r2 = _run_cli(["final", "--work", str(work), "--out", str(out)])
            self.assertIn("GUARD:", r2.stdout)
            self.assertEqual((out / "result.json").read_text(encoding="utf-8"), snap)

    def test_92_material_hashes_sha256_16(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p = pathlib.Path(td)
            inp, work, out = p / "in", p / "work", p / "out"
            inp.mkdir()
            shutil.copy2(DEMO / "case.json", inp / "case.json")
            _run_cli(["prep", "--input", str(inp), "--work", str(work), "--out", str(out)])
            _run_cli(["read", "1", "--work", str(work)])
            for f in ("ans_1.json", "ans_2.json", "ans_3.json"):
                shutil.copy2(DEMO / f, work / "litqa" / f)
            r = _run_cli(["final", "--work", str(work), "--out", str(out), "--strict"])
            self.assertEqual(r.returncode, 0)
            res = G.read_json_strict(out / "result.json")
            self.assertIn("case.json", res["provenance"].get("material_hashes", {}))
            self.assertEqual(len(res["provenance"]["material_hashes"]["case.json"]), 16)

    def test_93_template_subcommand_outputs_exact_qids_and_parts(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p = pathlib.Path(td)
            inp, work, out = p / "in", p / "work", p / "out"
            inp.mkdir()
            shutil.copy2(DEMO / "case.json", inp / "case.json")
            _run_cli(["prep", "--input", str(inp), "--work", str(work), "--out", str(out)])
            rt = _run_cli(["template", "--work", str(work)])
            self.assertEqual(rt.returncode, 0)
            data = json.loads(rt.stdout)
            self.assertEqual([x["question_id"] for x in data], ["Q1", "Q2", "Q3"])

    def test_94_output_schema_json_and_gain_verification_exist(self) -> None:
        schema = G.read_json_strict(ROOT / "references" / "output-schema.json")
        self.assertEqual(schema.get("type"), "object")
        self.assertIn("verification", schema.get("properties", {}))
        self.assertNotIn("recomputations", schema.get("properties", {}))
        gv = (ROOT / "references" / "gain_verification.md").read_text(encoding="utf-8")
        self.assertIn("evidence_check.json", gv)

    def test_95_minimal_result_example_has_watermark(self) -> None:
        ex = G.read_json_strict(DEMO / "result.example.json")
        self.assertIn("_EXAMPLE", ex)

    def test_96_l4_elided_expands_into_pure_contiguous_verbatim_quotes(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p = pathlib.Path(td)
            inp, work, out = p / "in", p / "work", p / "out"
            inp.mkdir()
            src_txt = "Reference PSC | 22.43 ± 0.48 (22.45) | 1.12 V | 17.9 ± 0.4 (18.3)."
            case = {
                "case_id": "elided-exp",
                "paper_id": "ELIDED-EXP",
                "paragraphs": [{"paragraph_id": "P1", "section": "Results", "text": src_txt}],
                "questions": [{"question_id": "Q1", "question": "汇报对照器件性能。"}],
            }
            G.write_json_atomic(inp / "case.json", case)
            _run_cli(["prep", "--input", str(inp), "--work", str(work), "--out", str(out)])
            _run_cli(["read", "1", "--work", str(work)])
            G.write_json_atomic(work / "litqa" / "ans_1.json", {
                "question_id": "Q1", "status": "answered", "answer": "Reference PSC PCE 为 22.43%，保留 17.9%。",
                "claims": [{
                    "part": "a", "text": "Reference PSC 效率为 22.43%，衰减后 17.9%。", "basis": "measured",
                    "evidence": [{"paragraph_id": "P1", "quote": "Reference PSC | 22.43 ± 0.48 (22.45) ... 17.9 ± 0.4 (18.3)"}],
                }],
            })
            r = _run_cli(["final", "--work", str(work), "--out", str(out), "--strict"])
            self.assertEqual(r.returncode, 0, r.stdout)
            res = G.read_json_strict(out / "result.json")
            evs = res["answers"][0]["claims"][0]["evidence"]
            self.assertEqual(len(evs), 2)
            for e in evs:
                self.assertNotIn("...", e["quote"])
                self.assertIn(e["quote"], src_txt)

    def test_97_colon_preamble_merged_into_part_a_not_separate_subpart(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p = pathlib.Path(td)
            inp, work, out = p / "in", p / "work", p / "out"
            inp.mkdir()
            case = {
                "case_id": "colon-pre",
                "paper_id": "COLON-PRE",
                "paragraphs": [{"paragraph_id": "P1", "section": "Results", "text": "Model A got 0.91 and Model B got 0.85."}],
                "questions": [{
                    "question_id": "Q1",
                    "question": "分析本文的教师-学生自适应消融实验（Table 6）与冷启动泛化评估（Table 8）：（1）汇报 Model A；（2）汇报 Model B。",
                }],
            }
            G.write_json_atomic(inp / "case.json", case)
            _run_cli(["prep", "--input", str(inp), "--work", str(work), "--out", str(out)])
            idx = G.read_json_strict(work / "litqa" / "index.json")
            parts = idx["questions"][0]["parts"]
            self.assertEqual([pt["part"] for pt in parts], ["a", "b"])

    def test_98_separator_only_quote_blocked_and_skipped_in_spans(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p = pathlib.Path(td)
            inp, work, out = p / "in", p / "work", p / "out"
            inp.mkdir()
            case = {
                "case_id": "sep-q",
                "paper_id": "SEP-Q",
                "paragraphs": [{
                    "paragraph_id": "P1", "section": "Results", "kind": "table",
                    "text": "Sample | Value\n--- | ---\nA | 12.5",
                }],
                "questions": [{"question_id": "Q1", "question": "汇报数值。"}],
            }
            G.write_json_atomic(inp / "case.json", case)
            _run_cli(["prep", "--input", str(inp), "--work", str(work), "--out", str(out)])
            idx = G.read_json_strict(work / "litqa" / "index.json")
            # Span 2 must be "A | 12.5", NOT "--- | ---"
            self.assertEqual(idx["paragraphs"][0]["spans"], ["Sample | Value", "A | 12.5"])
            _run_cli(["read", "1", "--work", str(work)])
            G.write_json_atomic(work / "litqa" / "ans_1.json", {
                "question_id": "Q1", "status": "answered", "answer": "A 为 12.5。",
                "claims": [{"part": "a", "text": "A 值为 12.5。", "basis": "measured",
                            "evidence": [{"paragraph_id": "P1", "quote": "--- | ---"}]}],
            })
            r = _run_cli(["final", "--work", str(work), "--out", str(out), "--strict"])
            self.assertEqual(r.returncode, 1)
            self.assertIn("separator-only quote", r.stdout)

    def test_99_line_safe_fuzzy_allows_omitted_citation_and_eq_ref(self) -> None:
        src1 = "The model outperforms prior baselines [12] with accuracy 94.2% at 25 °C."
        r1 = G.ground_quote_in_paragraph("The model outperfoms prior baselines with accuracy 94.2% at 25 °C.", src1)
        self.assertTrue(r1["matched"] and r1["verified"] == "repaired_to_source" and "[12]" in r1["quote"], r1)
        src2 = "We compute loss using Eq. (2) achieving RMSE of 0.42 across n = 5 folds."
        r2 = G.ground_quote_in_paragraph("We compute loss using acheiving RMSE of 0.42 across n = 5 folds.", src2)
        self.assertTrue(r2["matched"] and r2["verified"] == "repaired_to_source" and "Eq. (2)" in r2["quote"], r2)
        # Mutated measurement number (94.2 -> 94.5) must STILL be rejected
        r3 = G.ground_quote_in_paragraph("The model outperforms prior baselines [12] with accuracy 94.5% at 25 °C.", src1)
        self.assertFalse(r3["matched"], r3)

    def test_100_evidence_check_omits_monotonic_flag_when_not_triggered(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p = pathlib.Path(td)
            inp, work, out = p / "in", p / "work", p / "out"
            inp.mkdir()
            shutil.copy2(DEMO / "case.json", inp / "case.json")
            _run_cli(["prep", "--input", str(inp), "--work", str(work), "--out", str(out)])
            _run_cli(["read", "1", "--work", str(work)])
            for f in ("ans_1.json", "ans_2.json", "ans_3.json"):
                shutil.copy2(DEMO / f, work / "litqa" / f)
            _run_cli(["final", "--work", str(work), "--out", str(out), "--strict"])
            chk = G.read_json_strict(out / "evidence_check.json")
            self.assertNotIn("monotonic_guard_preserved", chk)

    def test_101_calc_subcommand_removed_and_result_omits_recomputations(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p = pathlib.Path(td)
            inp, work, out = p / "in", p / "work", p / "out"
            inp.mkdir()
            shutil.copy2(DEMO / "case.json", inp / "case.json")
            _run_cli(["prep", "--input", str(inp), "--work", str(work), "--out", str(out)])
            _run_cli(["read", "1", "--work", str(work)])
            rc = _run_cli(["calc", "--op", "pct_change", "8.0", "12.4", "--work", str(work)])
            self.assertNotEqual(rc.returncode, 0)
            for f in ("ans_1.json", "ans_2.json", "ans_3.json"):
                shutil.copy2(DEMO / f, work / "litqa" / f)
            rf = _run_cli(["final", "--work", str(work), "--out", str(out), "--strict"])
            self.assertEqual(rf.returncode, 0, rf.stdout)
            res = G.read_json_strict(out / "result.json")
            self.assertNotIn("recomputations", res)
            self.assertNotIn("## Recomputations Audit", (out / "answers.md").read_text(encoding="utf-8"))

    def test_102_prep_prints_inline_chunks_and_task_md(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p = pathlib.Path(td)
            inp, work, out = p / "in", p / "work", p / "out"
            inp.mkdir()
            shutil.copy2(DEMO / "case.json", inp / "case.json")
            (inp / "task.md").write_text("Write answers to /app/output/result.json with verbatim quotes.\n", encoding="utf-8")
            r = _run_cli(["prep", "--input", str(inp), "--work", str(work), "--out", str(out)])
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertIn("TASK_MD: Write answers to /app/output/result.json", r.stdout)
            self.assertIn("CHUNKS (1): 1=[P1..", r.stdout)
            self.assertLessEqual(len(r.stdout.encode("utf-8")), 7400)

    def test_103_attribution_zero_fp_on_table_rows_comparisons_and_footnotes(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p = pathlib.Path(td)
            inp, work, out = p / "in", p / "work", p / "out"
            inp.mkdir()
            case = {
                "case_id": "attr-nofp",
                "paper_id": "ATTR-NOFP",
                "paragraphs": [
                    {"paragraph_id": "P1", "section": "Results", "text": "Kang et al. | 353.0 | 631.00 ± 17.06 | 47.4 | 0.623 ± 0.010"},
                    {"paragraph_id": "P2", "section": "Results", "text": "DLM-DTI achieved 0.643 AUPRC using 24.56% of parameters compared to Kang et al."},
                    {"paragraph_id": "P3", "section": "Table 2", "text": "Table 2 Footnotes: (a) Toxic ratio TR follows Escher et al. (2020) eq 5."},
                ],
                "questions": [{"question_id": "Q1", "question": "汇报表格基线、对比结果与表注定义。"}],
            }
            G.write_json_atomic(inp / "case.json", case)
            _run_cli(["prep", "--input", str(inp), "--work", str(work), "--out", str(out)])
            _run_cli(["read", "1", "--work", str(work)])
            G.write_json_atomic(work / "litqa" / "ans_1.json", {
                "question_id": "Q1", "status": "answered", "answer": "表格基线 353.0M，对比 0.643，表注定义 TR。",
                "claims": [
                    {"part": "a", "text": "基线参数 353.0 M、AUPRC 0.623 ± 0.010。", "basis": "measured",
                     "evidence": [{"paragraph_id": "P1", "quote": "Kang et al. | 353.0 | 631.00 ± 17.06 | 47.4 | 0.623 ± 0.010"}]},
                    {"part": "b", "text": "DLM-DTI AUPRC 为 0.643，参数占比 24.56%。", "basis": "measured",
                     "evidence": [{"paragraph_id": "P2", "quote": "DLM-DTI achieved 0.643 AUPRC using 24.56% of parameters compared to Kang et al."}]},
                    {"part": "c", "text": "表 2 表注说明 TR 定义依据 eq 5。", "basis": "measured",
                     "evidence": [{"paragraph_id": "P3", "quote": "Table 2 Footnotes: (a) Toxic ratio TR follows Escher et al. (2020) eq 5."}]},
                ],
            })
            r = _run_cli(["final", "--work", str(work), "--out", str(out), "--strict"])
            self.assertEqual(r.returncode, 0, r.stdout)
            chk = G.read_json_strict(out / "evidence_check.json")
            self.assertEqual([a for a in chk["advisories"] if "ATTRIBUTION" in a], [], chk["advisories"])

    def test_104_named_per_question_patches_non_clobbering_and_done_receipt(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p = pathlib.Path(td)
            inp, work, out = p / "in", p / "work", p / "out"
            inp.mkdir()
            shutil.copy2(DEMO / "case.json", inp / "case.json")
            _run_cli(["prep", "--input", str(inp), "--work", str(work), "--out", str(out)])
            _run_cli(["read", "1", "--work", str(work)])
            for f in ("ans_1.json", "ans_2.json", "ans_3.json"):
                shutil.copy2(DEMO / f, work / "litqa" / f)
            G.write_json_atomic(work / "litqa" / "patch_Q1.json", {"question_id": "Q1", "add_conditions": ["patched_q1_cond"]})
            G.write_json_atomic(work / "litqa" / "patch_Q2.json", {"question_id": "Q2", "add_conditions": ["patched_q2_cond"]})
            r = _run_cli(["final", "--work", str(work), "--out", str(out), "--strict"])
            self.assertEqual(r.returncode, 0, r.stdout)
            self.assertIn("RECEIPT: result.json=", r.stdout)
            res = G.read_json_strict(out / "result.json")
            self.assertIn("patched_q1_cond", res["answers"][0]["conditions"])
            self.assertIn("patched_q2_cond", res["answers"][1]["conditions"])

    def test_105_doc_version_and_feature_consistency_across_repo(self) -> None:
        ver = L.VERSION
        self.assertEqual(ver, "5.1.2")
        must_match_ver = [
            "SKILL.md", "README.md", "SUBMISSION.md", "REVIEWER_GUIDE.md",
            "benchmarks/BENCHMARK.md", "benchmarks/run_ablation.py",
            "references/gain_verification.md", "references/output-schema.json",
            "references/domain-rules.md", "references/output-schema.md",
            "scripts/guardrails.py", "scripts/litqa.py",
            "examples/minimal/case.json", "examples/minimal/run_example.sh",
            "examples/minimal/result.example.json",
        ]
        stale_re = re.compile(r"\bv?(?:3\.0\.0|3\.1\.0|3\.2\.0|3\.3\.0|4\.0\.0|4\.1\.0|4\.2\.0|5\.0\.0|5\.0\.1|5\.0\.2|5\.0\.3|5\.1\.0|5\.1\.1)\b")
        bad_default_auto = re.compile(r"(?:确定性\s*`?AUTO_QUOTE`?\s*零返工|deterministic\s+`?AUTO_QUOTE`?\s+attaching|Default\s+`?final`?\s+auto-attaches)", re.I)
        stale_feat_re = re.compile(r"(?:litqa\.py\s+calc|\brecomputations\b|9-radar|9\s*雷达|MAX_RESULT_BYTES|verify_qa\.py|6-file|6\s*件套)", re.I)
        for rel in must_match_ver:
            txt = (ROOT / rel).read_text(encoding="utf-8")
            self.assertIn(ver, txt, f"{rel} missing current version {ver}")
            self.assertFalse(stale_re.search(txt), f"{rel} contains stale version string: {stale_re.findall(txt)}")
            self.assertFalse(bad_default_auto.search(txt), f"{rel} falsely claims AUTO_QUOTE is enabled by default")
            self.assertFalse(stale_feat_re.search(txt), f"{rel} contains removed/phantom feature reference: {stale_feat_re.findall(txt)}")

    def test_106_fuzzy_snap_rejects_digit_mutation_and_prev_row_bleed(self) -> None:
        src = (
            "Teacher only | 0.911 ± 0.002 | 0.635 ± 0.002 | 0.880 ± 0.012 | 0.800 ± 0.014\n"
            "Adaptation | **0.912** ± **0.004** | **0.643** ± **0.006** | **0.888** ± **0.014** | 0.793 ± 0.015"
        )
        # Hallucinated 0.014 in last cell must NOT snap by bleeding 0.014 from previous row
        bad_q = "Adaptation | **0.912** ± **0.004** | **0.643** ± **0.006** | **0.888** ± **0.014** | 0.793 ± 0.014"
        res_bad = G.ground_quote_in_paragraph(bad_q, src)
        self.assertFalse(res_bad["matched"], res_bad)
        # Genuine word typo with identical ordered numbers still snaps cleanly
        typo_q = "Adaptaton | **0.912** ± **0.004** | **0.643** ± **0.006** | **0.888** ± **0.014** | 0.793 ± 0.015"
        res_ok = G.ground_quote_in_paragraph(typo_q, src)
        self.assertTrue(res_ok["matched"], res_ok)
        self.assertIn("0.793 ± 0.015", res_ok["quote"])

    def test_107_grep_accepts_posix_flags_i_E_F(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p = pathlib.Path(td)
            inp, work, out = p / "in", p / "work", p / "out"
            inp.mkdir()
            shutil.copy2(DEMO / "case.json", inp / "case.json")
            _run_cli(["prep", "--input", str(inp), "--work", str(work), "--out", str(out)])
            # Uppercase regex with -i must match case-insensitively (not treat -i as literal pattern)
            r1 = _run_cli(["grep", "-i", "NANOFILTRATION|MEMBRANES", "--work", str(work)])
            self.assertEqual(r1.returncode, 0, r1.stderr)
            self.assertNotIn("0 matching paragraphs", r1.stdout)
            self.assertIn("[P1", r1.stdout)
            # -E and -n harmlessly accepted; -F escapes regex metacharacters
            r2 = _run_cli(["grep", "-E", "-n", "-i", "GO-PA", "--work", str(work)])
            self.assertEqual(r2.returncode, 0, r2.stderr)
            self.assertIn("[P4", r2.stdout)
            r3 = _run_cli(["grep", "-F", "8.0 ± 0.4", "--work", str(work)])
            self.assertEqual(r3.returncode, 0, r3.stderr)
            self.assertIn("[P4", r3.stdout)

    def test_108_absence_claim_empty_evidence_blocked_by_noevidence(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p = pathlib.Path(td)
            inp, work, out = p / "in", p / "work", p / "out"
            inp.mkdir()
            shutil.copy2(DEMO / "case.json", inp / "case.json")
            _run_cli(["prep", "--input", str(inp), "--work", str(work), "--out", str(out)])
            _run_cli(["read", "1", "--work", str(work)])
            for f in ("ans_1.json", "ans_2.json", "ans_3.json"):
                shutil.copy2(DEMO / f, work / "litqa" / f)
            d3 = G.read_json_strict(work / "litqa" / "ans_3.json")
            d3["claims"][1]["evidence"] = []
            G.write_json_atomic(work / "litqa" / "ans_3.json", d3)
            r = _run_cli(["final", "--work", str(work), "--out", str(out), "--strict"])
            self.assertEqual(r.returncode, 1)
            self.assertIn("NOEVIDENCE Q3-C2", r.stdout)

    def test_109_prep_middle_trims_section_map_preserving_radars_chunks_pace(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p = pathlib.Path(td)
            inp, work, out = p / "in", p / "work", p / "out"
            inp.mkdir()
            paras = [
                {"paragraph_id": "P01", "section": "Abstract", "text": "Abstract reports 99.9% yield in 500 samples."},
            ]
            for i in range(2, 42):
                paras.append({
                    "paragraph_id": f"P{i:02d}",
                    "section": f"Section {i:02d} Detailed Experimental Subheading Number {i:02d} With Long Title",
                    "text": f"Body paragraph {i:02d} reports standard measurement 12.5 MPa across batch {i}.",
                })
            paras.append({
                "paragraph_id": "P42", "section": "Results", "kind": "table",
                "text": "Table 1.\nModel | Precision | Recall | F1\nBadModel | 0.80 | 0.70 | 0.95",
            })
            long_q = "请系统汇总本文全部实验数据、表格参数、对照组条件、统计显著性与边界限制，并逐项拆解：（1）主实验结果；（2）消融与机理对比；（3）局限与未报告项。" * 3
            G.write_json_atomic(inp / "case.json", {
                "case_id": "mid-trim", "paper_id": "MID-TRIM", "paragraphs": paras,
                "questions": [
                    {"question_id": "Q1", "question": long_q},
                    {"question_id": "Q2", "question": long_q},
                    {"question_id": "Q3", "question": long_q},
                ],
            })
            r = _run_cli(["prep", "--input", str(inp), "--work", str(work), "--out", str(out)])
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertLessEqual(len(r.stdout.encode("utf-8")), 7400)
            # Radars, CHUNKS, PACE and CLOCK must ALL survive middle-trimming!
            self.assertIn("CHECK TABLE_SANITY", r.stdout)
            self.assertIn("CHECK ORPHAN_NUMBERS", r.stdout)
            self.assertIn("CHUNKS (", r.stdout)
            self.assertIn("PACE:", r.stdout)
            self.assertIn("[CLOCK]", r.stdout)

    def test_110_prep_prints_case_instruction_and_aliases(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p = pathlib.Path(td)
            inp, work, out = p / "in", p / "work", p / "out"
            inp.mkdir()
            G.write_json_atomic(inp / "case.json", {
                "case_id": "ci-1", "paper_id": "CI-1",
                "instruction": "Must preserve exact unit scaling and flag omitted negative controls.",
                "paragraphs": [{"paragraph_id": "P1", "section": "Results", "text": "Yield was 85.2%."}],
                "questions": [{"question_id": "Q1", "question": "报告产率。"}],
            })
            r = _run_cli(["prep", "--input", str(inp), "--work", str(work), "--out", str(out)])
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn("CASE_INSTRUCTION: Must preserve exact unit scaling", r.stdout)

    def test_111_three_silent_when_clean_radars_trigger_and_stay_silent(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p = pathlib.Path(td)
            # Clean case: none of the 3 new radars should print anything
            inp0, work0, out0 = p / "in0", p / "w0", p / "o0"
            inp0.mkdir()
            shutil.copy2(DEMO / "case.json", inp0 / "case.json")
            r0 = _run_cli(["prep", "--input", str(inp0), "--work", str(work0), "--out", str(out0)])
            self.assertEqual(r0.returncode, 0)
            for tag in ("NEG_CONTROL/OMISSION_RATIONALE", "STAT_GROUPS/UNIT_SCALES", "BOUNDS_AND_DF"):
                self.assertNotIn(tag, r0.stdout)
            # Triggered case: all 3 fire cleanly
            inp1, work1, out1 = p / "in1", p / "w1", p / "o1"
            inp1.mkdir()
            G.write_json_atomic(inp1 / "case.json", {
                "case_id": "r3", "paper_id": "R3",
                "paragraphs": [
                    {"paragraph_id": "P1", "section": "Methods", "text": "Total N = 40 samples; concentrations measured in 5 mg/L and 120 ng/L; compound X was below the limit of detection and omitted because signal was indistinguishable from noise."},
                    {"paragraph_id": "P2", "section": "Results", "kind": "table", "text": "Group | Score | Flux\nA | 12.4 ± 0.5a | 8.1 ± 0.2a\nB | 9.2 ± 0.4b | 6.0 ± 0.3b\nC | 10.5 ± 0.3ab | 7.2 ± 0.2ab"},
                    {"paragraph_id": "P3", "section": "Results", "text": "ANOVA yielded F(2, 95) = 6.42, effect -0.35 (95% CI: 0.42 to -0.28)."},
                ],
                "questions": [{"question_id": "Q1", "question": "汇总结果。"}],
            })
            r1 = _run_cli(["prep", "--input", str(inp1), "--work", str(work1), "--out", str(out1)])
            self.assertEqual(r1.returncode, 0, r1.stderr)
            self.assertIn("WATCH NEG_CONTROL/OMISSION_RATIONALE: P1", r1.stdout)
            self.assertIn("WATCH STAT_GROUPS/UNIT_SCALES:", r1.stdout)
            self.assertIn("CHECK BOUNDS_AND_DF:", r1.stdout)

    def test_112_polarity_and_inline_math_guards_block_errors_with_zero_fp(self) -> None:
        self.assertTrue(L._check_polarity_inversions("参数从 1.2 上升到 0.8"))
        self.assertTrue(L._check_polarity_inversions("Value decreased from 5.0 to 9.2 MPa"))
        self.assertEqual(L._check_polarity_inversions("参数从 8.0 提升至 12.4 LMH/bar"), [])
        self.assertEqual(L._check_polarity_inversions("从 1 mg 降至 500 µg"), [])  # cross-unit skipped
        self.assertTrue(L._check_inline_math("相对增幅为 (12.4 - 8.0) / 8.0 × 100% = +5.5%"))
        self.assertEqual(L._check_inline_math("相对增幅为 (12.4 - 8.0) / 8.0 × 100% = +55.0%"), [])
        self.assertEqual(L._check_inline_math("三项之和 7.50 + 3.17 + 8.42 = 19.09"), [])
        self.assertEqual(L._check_inline_math("原文误写 0.127 + 0.477 = 1.000"), [])

    def test_113_unanswered_sync_blocks_partial_missing_unanswered_parts(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p = pathlib.Path(td)
            inp, work, out = p / "in", p / "work", p / "out"
            inp.mkdir()
            shutil.copy2(DEMO / "case.json", inp / "case.json")
            _run_cli(["prep", "--input", str(inp), "--work", str(work), "--out", str(out)])
            _run_cli(["read", "1", "--work", str(work)])
            for f in ("ans_1.json", "ans_2.json", "ans_3.json"):
                shutil.copy2(DEMO / f, work / "litqa" / f)
            d3 = G.read_json_strict(work / "litqa" / "ans_3.json")
            d3["status"] = "partial"
            d3["unanswered_parts"] = []  # missing mirror of not_reported!
            G.write_json_atomic(work / "litqa" / "ans_3.json", d3)
            r = _run_cli(["final", "--work", str(work), "--out", str(out), "--strict"])
            self.assertEqual(r.returncode, 1)
            self.assertIn("UNANSWERED_SYNC Q3", r.stdout)

    def test_114_cite_parity_blocks_prose_pid_missing_from_question_evidence(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p = pathlib.Path(td)
            inp, work, out = p / "in", p / "work", p / "out"
            inp.mkdir()
            shutil.copy2(DEMO / "case.json", inp / "case.json")
            _run_cli(["prep", "--input", str(inp), "--work", str(work), "--out", str(out)])
            _run_cli(["read", "1", "--work", str(work)])
            for f in ("ans_1.json", "ans_2.json", "ans_3.json"):
                shutil.copy2(DEMO / f, work / "litqa" / f)
            d1 = G.read_json_strict(work / "litqa" / "ans_1.json")
            d1["conditions"].append("局限边界见 P7")  # P7 not cited in Q1 claims!
            G.write_json_atomic(work / "litqa" / "ans_1.json", d1)
            r = _run_cli(["final", "--work", str(work), "--out", str(out), "--strict"])
            self.assertEqual(r.returncode, 1)
            self.assertIn("CITE_PARITY Q1", r.stdout)
            self.assertIn("P7", r.stdout)

    def test_115_csv_reconciled_status_and_answers_md_rich_auditability(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p = pathlib.Path(td)
            inp, work, out = p / "in", p / "work", p / "out"
            inp.mkdir()
            shutil.copy2(DEMO / "case.json", inp / "case.json")
            _run_cli(["prep", "--input", str(inp), "--work", str(work), "--out", str(out)])
            _run_cli(["read", "1", "--work", str(work)])
            for f in ("ans_1.json", "ans_2.json", "ans_3.json"):
                shutil.copy2(DEMO / f, work / "litqa" / f)
            # Trigger answered -> partial reconciliation on Q1 via unanswered_parts
            d1 = G.read_json_strict(work / "litqa" / "ans_1.json")
            d1["unanswered_parts"] = [{"part": "b", "text": "extra open check", "reason": "not measured"}]
            G.write_json_atomic(work / "litqa" / "ans_1.json", d1)
            _run_cli(["final", "--work", str(work), "--out", str(out)])
            csv_txt = (out / "evidence-links.csv").read_text(encoding="utf-8")
            self.assertIn("Q1,partial,Q1-C1", csv_txt)
            self.assertNotIn("Q1,answered,Q1-C1", csv_txt)
            md_txt = (out / "answers.md").read_text(encoding="utf-8")
            self.assertIn("Side A `P1`", md_txt)
            self.assertIn("while maintaining 98.5% Na2SO4 rejection.", md_txt)
            self.assertIn("Side B `P4`", md_txt)
            self.assertIn("**Read sections**:", md_txt)
            self.assertIn("Status reconciliation", md_txt)
            chk = G.read_json_strict(out / "evidence_check.json")
            self.assertEqual(chk["case_id"], "DEMO-MEMBRANE-01")
            self.assertIn("per_question_status", chk)

    def test_116_answers_md_survives_additional_properties_false_contract(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p = pathlib.Path(td)
            inp, work, out = p / "in", p / "work", p / "out"
            inp.mkdir()
            case = json.loads((DEMO / "case.json").read_text(encoding="utf-8"))
            case["output_contract"] = {
                "type": "object",
                "additionalProperties": False,
                "required": ["status", "answers"],
                "properties": {
                    "status": {"type": "string", "enum": ["answered", "partial", "insufficient_evidence", "input_error"]},
                    "answers": {"type": "array"},
                },
            }
            G.write_json_atomic(inp / "case.json", case)
            _run_cli(["prep", "--input", str(inp), "--work", str(work), "--out", str(out)])
            _run_cli(["read", "1", "--work", str(work)])
            for f in ("ans_1.json", "ans_2.json", "ans_3.json"):
                shutil.copy2(DEMO / f, work / "litqa" / f)
            r = _run_cli(["final", "--work", str(work), "--out", str(out), "--strict"])
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertTrue((out / "answers.md").is_file())
            self.assertIn("## Q1 [answered]", (out / "answers.md").read_text(encoding="utf-8"))

    def test_117_descriptive_contract_skips_singular_claim_clone_and_dedups_location(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p = pathlib.Path(td)
            inp, work, out = p / "in", p / "work", p / "out"
            inp.mkdir()
            case = json.loads((DEMO / "case.json").read_text(encoding="utf-8"))
            case["output_contract"] = {
                "format": "json",
                "identifiers": ["case_id", "paper_id", "material_version"],
                "claim": ["text", "kind", "evidence"],
                "status": "answered|partial|insufficient_evidence|input_error",
            }
            G.write_json_atomic(inp / "case.json", case)
            _run_cli(["prep", "--input", str(inp), "--work", str(work), "--out", str(out)])
            _run_cli(["read", "1", "--work", str(work)])
            for f in ("ans_1.json", "ans_2.json", "ans_3.json"):
                shutil.copy2(DEMO / f, work / "litqa" / f)
            r = _run_cli(["final", "--work", str(work), "--out", str(out), "--strict"])
            self.assertEqual(r.returncode, 0, r.stdout)
            res = G.read_json_strict(out / "result.json")
            self.assertIn("claims", res)
            self.assertNotIn("claim", res, "descriptive singular 'claim' must not duplicate claims[]")
            self.assertNotIn("identifiers", res)
            # Q1-C1 cites P2, P4, P4, P5 -> deduplicated location must be ['P2', 'P4', 'P5']
            self.assertEqual(res["claims"][0]["location"], ["P2", "P4", "P5"])

    def test_118_patch_supports_claims_key_and_flags_unknown_or_unmatched(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p = pathlib.Path(td)
            inp, work, out = p / "in", p / "work", p / "out"
            inp.mkdir()
            shutil.copy2(DEMO / "case.json", inp / "case.json")
            _run_cli(["prep", "--input", str(inp), "--work", str(work), "--out", str(out)])
            _run_cli(["read", "1", "--work", str(work)])
            for f in ("ans_1.json", "ans_2.json", "ans_3.json"):
                shutil.copy2(DEMO / f, work / "litqa" / f)
            G.write_json_atomic(work / "litqa" / "patch_Q1.json", {
                "question_id": "Q1", "bogus_key": 123, "replace_claims": {"Q1-C99": {"text": "x"}},
            })
            r_bad = _run_cli(["final", "--work", str(work), "--out", str(out), "--strict"])
            self.assertEqual(r_bad.returncode, 1)
            self.assertIn("unsupported patch key", r_bad.stdout)
            self.assertIn("Q1-C99", r_bad.stdout)
            # Replacing full claims[] via patch works cleanly
            orig_claims = G.read_json_strict(DEMO / "ans_1.json")["claims"]
            G.write_json_atomic(work / "litqa" / "patch_Q1.json", {"question_id": "Q1", "claims": orig_claims})
            r_ok = _run_cli(["final", "--work", str(work), "--out", str(out), "--strict"])
            self.assertEqual(r_ok.returncode, 0, r_ok.stdout)

    def test_119_check_validates_conflicts_enums_and_result_example_matches_schema(self) -> None:
        schema = G.read_json_strict(ROOT / "references" / "output-schema.json")
        ex = G.read_json_strict(DEMO / "result.example.json")
        ex.pop("_EXAMPLE", None)
        errs: list[str] = []
        G._validate_node(ex, schema, "$", errs)
        self.assertEqual(errs, [], f"result.example.json violates output-schema.json: {errs}")
        with tempfile.TemporaryDirectory() as td:
            p = pathlib.Path(td)
            inp, work, out = p / "in", p / "work", p / "out"
            inp.mkdir()
            shutil.copy2(DEMO / "case.json", inp / "case.json")
            _run_cli(["prep", "--input", str(inp), "--work", str(work), "--out", str(out)])
            _run_cli(["read", "1", "--work", str(work)])
            for f in ("ans_1.json", "ans_2.json", "ans_3.json"):
                shutil.copy2(DEMO / f, work / "litqa" / f)
            _run_cli(["final", "--work", str(work), "--out", str(out), "--strict"])
            res = G.read_json_strict(out / "result.json")
            res["answers"][1]["conflicts"][0]["a"]["quote"] = "Tampered conflict quote."
            res["answers"][0]["status"] = "bogus_status"
            G.write_json_atomic(out / "result.json", res)
            rc = _run_cli(["check", "--work", str(work), "--out", str(out)])
            self.assertEqual(rc.returncode, 1)
            self.assertIn("invalid status", rc.stdout)
            self.assertIn("conflict.a: quote unverified", rc.stdout)

    def test_120_polarity_and_math_zero_fp_on_improved_chained_eq_and_percent_mul(self) -> None:
        # Lower-is-better "improved" / "提升" must NOT trigger POLARITY
        self.assertEqual(L._check_polarity_inversions("IC50 improved from 12.4 nM to 3.1 nM."), [])
        self.assertEqual(L._check_polarity_inversions("Error improved from 8.5% to 2.1%."), [])
        self.assertEqual(L._check_polarity_inversions("检测限从 50 nM 提升至 8 nM。"), [])
        # Chained equations and percentage multiplication/subtraction must NOT trigger MATH
        self.assertEqual(L._check_inline_math("(12.4 - 8.0) / 8.0 = 4.4 / 8.0 = 55.0%"), [])
        self.assertEqual(L._check_inline_math("2 × 0.80 × 0.70 / (0.80 + 0.70) = 1.12 / 1.50 = 0.7467"), [])
        self.assertEqual(L._check_inline_math("120 × 15% = 18"), [])
        self.assertEqual(L._check_inline_math("50% × 20% = 10%"), [])
        self.assertEqual(L._check_inline_math("1 - 20% = 80%"), [])
        # Genuine errors still caught
        self.assertTrue(L._check_inline_math("120 × 15% = 180"))
        self.assertTrue(L._check_polarity_inversions("Latency increased from 120 ms to 45 ms"))

    def test_121_source_groups_supports_both_dict_objects_and_string_refs(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p = pathlib.Path(td)
            inp, work, out = p / "in", p / "work", p / "out"
            inp.mkdir()
            shutil.copy2(DEMO / "case.json", inp / "case.json")
            _run_cli(["prep", "--input", str(inp), "--work", str(work), "--out", str(out)])
            _run_cli(["read", "1", "--work", str(work)])
            G.write_json_atomic(work / "litqa" / "source_groups.json", {
                "std_note": [
                    {"paragraph_id": "P5", "quote": "Table 1 note: Values represent mean ± SD across n = 3 independent membrane coupons tested for 2 h."},
                    "P2:1",
                ]
            })
            for f in ("ans_1.json", "ans_2.json", "ans_3.json"):
                shutil.copy2(DEMO / f, work / "litqa" / f)
            d1 = G.read_json_strict(work / "litqa" / "ans_1.json")
            d1["claims"][0]["refs"] = ["@std_note"]
            G.write_json_atomic(work / "litqa" / "ans_1.json", d1)
            r = _run_cli(["final", "--work", str(work), "--out", str(out), "--strict"])
            self.assertEqual(r.returncode, 0, r.stdout)

    def test_122_stat_group_two_col_table_multiline_and_cite_parity_range_exempt(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p = pathlib.Path(td)
            inp, work, out = p / "in", p / "work", p / "out"
            inp.mkdir()
            case = {
                "case_id": "sg2", "paper_id": "SG2",
                "paragraphs": [
                    {"paragraph_id": "P1", "section": "Results", "kind": "table", "text": "Group | Yield\nA | 12.4 ± 0.5a\nB | 9.2 ± 0.4b\nC | 10.5 ± 0.3ab"},
                    {"paragraph_id": "P2", "section": "Methods", "text": "Reference P25 TiO2 catalyst was compared under standard light."},
                    {"paragraph_id": "P25", "section": "Discussion", "text": "Unrelated discussion paragraph 25."},
                ],
                "questions": [{"question_id": "Q1", "question": "报告产率与参比催化剂。"}],
            }
            G.write_json_atomic(inp / "case.json", case)
            rp = _run_cli(["prep", "--input", str(inp), "--work", str(work), "--out", str(out)])
            self.assertEqual(rp.returncode, 0, rp.stderr)
            self.assertIn("WATCH STAT_GROUPS/UNIT_SCALES:", rp.stdout)
            _run_cli(["read", "1", "--work", str(work)])
            G.write_json_atomic(work / "litqa" / "ans_1.json", {
                "question_id": "Q1", "status": "answered",
                "answer": "基于 P1–P2 审查，参比 P25 TiO2 催化体系与 A/B/C 组产率分别为 12.4 ± 0.5a、9.2 ± 0.4b、10.5 ± 0.3ab。",
                "claims": [{
                    "part": "a", "text": "A/B/C 组产率为 12.4 ± 0.5、9.2 ± 0.4、10.5 ± 0.3，参比催化剂为 P25 TiO2。",
                    "basis": "measured",
                    "evidence": [
                        {"paragraph_id": "P1", "quote": "A | 12.4 ± 0.5a"},
                        {"paragraph_id": "P1", "quote": "B | 9.2 ± 0.4b"},
                        {"paragraph_id": "P1", "quote": "C | 10.5 ± 0.3ab"},
                        {"paragraph_id": "P2", "quote": "Reference P25 TiO2 catalyst was compared under standard light."},
                    ],
                }],
            })
            rf = _run_cli(["final", "--work", str(work), "--out", str(out), "--strict"])
            self.assertEqual(rf.returncode, 0, rf.stdout)

    def test_123_cmd_check_handles_corrupt_json_gracefully_without_traceback(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p = pathlib.Path(td)
            inp, work, out = p / "in", p / "work", p / "out"
            inp.mkdir()
            shutil.copy2(DEMO / "case.json", inp / "case.json")
            _run_cli(["prep", "--input", str(inp), "--work", str(work), "--out", str(out)])
            (out / "result.json").write_text("{CORRUPT JSON", encoding="utf-8")
            rc = _run_cli(["check", "--work", str(work), "--out", str(out)])
            self.assertEqual(rc.returncode, 1)
            self.assertIn("CHECK FAIL", rc.stdout)
            self.assertNotIn("Traceback", rc.stderr)

    def test_124_cite_parity_exempts_ml_f1_metric_and_chinese_ranges_and_degussa_p25(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p = pathlib.Path(td)
            inp, work, out = p / "in", p / "work", p / "out"
            inp.mkdir()
            case = {
                "case_id": "mlf1", "paper_id": "MLF1",
                "paragraphs": [
                    {"paragraph_id": "P1", "section": "Results", "text": "Our classifier achieved F1 = 0.85 (macro-F1 0.82) on Degussa P25 (TiO2) imagery."},
                    {"paragraph_id": "P7", "section": "Discussion", "text": "Discussion summary paragraph 7."},
                    {"paragraph_id": "P25", "section": "Methods", "text": "Unrelated methods paragraph 25."},
                    {"paragraph_id": "F1", "section": "Figures", "text": "Figure 1: Architecture diagram."},
                ],
                "questions": [{"question_id": "Q1", "question": "报告分类器 F1 指标。"}],
            }
            G.write_json_atomic(inp / "case.json", case)
            _run_cli(["prep", "--input", str(inp), "--work", str(work), "--out", str(out)])
            _run_cli(["read", "1", "--work", str(work)])
            G.write_json_atomic(work / "litqa" / "ans_1.json", {
                "question_id": "Q1", "status": "answered",
                "answer": "基于 P1 至 P7 审查，模型在 Degussa P25 (TiO2) 图像上达到 F1 = 0.85、macro-F1 为 0.82（F1-score 稳健），敏感性分析未在 P25 中报告。",
                "claims": [{
                    "part": "a", "text": "模型 F1 为 0.85，macro-F1 为 0.82。",
                    "basis": "measured",
                    "evidence": [{"paragraph_id": "P1", "quote": "Our classifier achieved F1 = 0.85 (macro-F1 0.82) on Degussa P25 (TiO2) imagery."}],
                }],
            })
            r_ok = _run_cli(["final", "--work", str(work), "--out", str(out), "--strict"])
            self.assertEqual(r_ok.returncode, 0, r_ok.stdout)
            # Genuine uncited paragraph mention ("如 P7 所示") MUST still be blocked
            d1 = G.read_json_strict(work / "litqa" / "ans_1.json")
            d1["answer"] += " 此外如 P7 所示还有补充讨论。"
            G.write_json_atomic(work / "litqa" / "ans_1.json", d1)
            r_bad = _run_cli(["final", "--work", str(work), "--out", str(out), "--strict"])
            self.assertEqual(r_bad.returncode, 1)
            self.assertIn("CITE_PARITY Q1", r_bad.stdout)

    def test_125_stat_group_regex_captures_adjacent_multi_column_pipe_cells(self) -> None:
        row = "| 10.2 a | 12.4 b | 15.1 c | 14.0 ab | 8.1 e |"
        letters = L._STAT_GROUP_CELL_RE.findall(row)
        self.assertEqual(letters, ["a", "b", "c", "ab", "e"])

    def test_126_polarity_exempts_ambiguous_tigao_but_blocks_shangsheng(self) -> None:
        self.assertEqual(L._check_polarity_inversions("定位精度从 0.5 mm 提高到 0.1 mm。"), [])
        errs = L._check_polarity_inversions("误差从 0.5 mm 上升到 0.1 mm。")
        self.assertTrue(errs, "strict upward verb '上升' must still block 0.5 -> 0.1")

    def test_127_inline_math_rejects_wrong_pct_unit_and_exempts_sci_x_and_author_report(self) -> None:
        self.assertTrue(L._check_inline_math("计算 120 × 15% = 18%"), "120 * 15% = 18, not 18%")
        self.assertEqual(L._check_inline_math("计算 120 × 15% = 18"), [])
        self.assertEqual(L._check_inline_math("叠加效率 50% × 20% = 10%"), [])
        self.assertEqual(L._check_inline_math("变化量 98.5% - 98.1% = 0.4%"), [])
        self.assertEqual(L._check_inline_math("增幅 (150 - 100) / 100 * 100% = 50%"), [])
        self.assertEqual(L._check_inline_math("常数比 5 / 2 = 2.5 x 10^-3"), [])
        self.assertEqual(L._check_inline_math("作者报告 1 + 1 = 3（与正文冲突）"), [])

    def test_128_cmd_check_handles_non_dict_claims_and_evidence_without_crash(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p = pathlib.Path(td)
            inp, work, out = p / "in", p / "work", p / "out"
            inp.mkdir()
            shutil.copy2(DEMO / "case.json", inp / "case.json")
            _run_cli(["prep", "--input", str(inp), "--work", str(work), "--out", str(out)])
            G.write_json_atomic(out / "result.json", {
                "case_id": "minimal-demo-01",
                "paper_id": "DEMO-2026",
                "status": "answered",
                "answers": [
                    {"question_id": "Q1", "status": "answered", "answer": "ok", "claims": ["not-a-dict", {"claim_id": "Q1-C1", "kind": "reported", "evidence": ["bad-ev"]}]},
                    {"question_id": "Q2", "status": "answered", "answer": "ok", "claims": []},
                    {"question_id": "Q3", "status": "answered", "answer": "ok", "claims": []},
                ],
            })
            rc = _run_cli(["check", "--work", str(work), "--out", str(out)])
            self.assertEqual(rc.returncode, 1)
            self.assertIn("non-object claim entry", rc.stdout)
            self.assertIn("non-object evidence entry", rc.stdout)
            self.assertNotIn("Traceback", rc.stderr)

    def test_129_corrupt_source_groups_json_reported_as_draft_error(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p = pathlib.Path(td)
            inp, work, out = p / "in", p / "work", p / "out"
            inp.mkdir()
            shutil.copy2(DEMO / "case.json", inp / "case.json")
            _run_cli(["prep", "--input", str(inp), "--work", str(work), "--out", str(out)])
            _run_cli(["read", "1", "--work", str(work)])
            for f in ("ans_1.json", "ans_2.json", "ans_3.json"):
                shutil.copy2(DEMO / f, work / "litqa" / f)
            (work / "litqa" / "source_groups.json").write_text("{BROKEN", encoding="utf-8")
            rf = _run_cli(["final", "--work", str(work), "--out", str(out), "--strict"])
            self.assertEqual(rf.returncode, 1)
            self.assertIn("source_groups.json: invalid JSON", rf.stdout)

    def test_130_schema_validator_enforces_ref_siblings_minlength_and_minimum(self) -> None:
        schema = {
            "$defs": {"baseStr": {"type": "string"}},
            "type": "object",
            "properties": {
                "qid": {"$ref": "#/$defs/baseStr", "minLength": 1},
                "count": {"type": "integer", "minimum": 0},
            },
        }
        errs: list[str] = []
        G._validate_node({"qid": "", "count": -1}, schema, "$", errs)
        self.assertEqual(len(errs), 2, errs)
        self.assertTrue(any("minLength" in e for e in errs), errs)
        self.assertTrue(any("minimum" in e for e in errs), errs)

    def test_131_readme_local_cli_example_and_no_stale_single_pass_contradiction(self) -> None:
        txt = (ROOT / "README.md").read_text(encoding="utf-8")
        self.assertIn("examples/minimal", txt)
        self.assertIn("immediate per-question `final` assembly", txt)
        self.assertNotIn("single final assembly pass", txt)


if __name__ == "__main__":
    unittest.main(verbosity=2)
