# Reviewer Guide — `literature-qa` v5.1.2

## 1. Architecture & File Map

| Component | Purpose |
|---|---|
| `SKILL.md` | Mount-agnostic 5-step Harbor protocol (`<= 7.0 KB` UTF-8 zero-pruning, `python3 /skills/*/scripts/litqa.py`), engineered for `64 req / 900 s / 16,384 tok` + `8,192 B` universal tool pruner with adaptive compact/long pacing (`1 Q/turn + final`) |
| `scripts/litqa.py` | Zero-dependency CLI (`prep`, `read`, `show`, `grep`, `scan`, `template`, `final`, `check`): multi-file ingestion, `CASE_INSTRUCTION` & `TASK_MD` pass-through, `sha256_16` hashes, 5 core + 3 silent-when-clean radars (`scan.json`) + `LOST_EQUATION`, middle-trimmed `<= 7.4 KB` digest, `<= 7.2 KB` chunks w/ 420s pace gate, `patch_<qid>.json` overrides, blocking `QUOTE`/`POLARITY`/`MATH`/`CITE_PARITY`/`UNANSWERED_SYNC`/`NOEVIDENCE`/`PLACEHOLDER` guards, zero-FP attribution/absence audits, monotonic checkpoint guard, clean multi-line `indent=1` JSON, and 5-file atomic emission |
| `scripts/guardrails.py` | Reusable stdlib runtime guardrails: strict JSON I/O, silent PDF/DOCX/XML/HTML/TeX extraction, dynamic `output_contract` adapter/validator (skipping descriptive singular aliases), index-mapped L1/L2 superscript/LaTeX grounding, `L4_elided` contiguous expansion, line-isolated & structural-ref-aware `>= 0.86` fuzzy snap w/ table-row bleed block & double numeric boundary guard, bilingual zero-FP numeric tracer, recursive placeholder scanner, safe AST math |
| `templates/answer.template.json` | Synthetic single-question draft template illustrating the core draft JSON structure |
| `references/domain-rules.md` | 4-tier `basis`→`kind`, Table↔Footnote, conflict, and verified-absence rules |
| `references/output-schema.md` & `.json` | Human-readable field dictionary (5 deliverables, 12-column CSV) + formal JSON Schema Draft 2020-12 |
| `references/gain_verification.md` | Fair same-budget baseline comparison protocol & machine-computable quality/efficiency/verifiability gain metrics |
| `examples/minimal/` | Self-contained 8-paragraph synthetic paper + 3 Chinese questions + 1-command demo `run_example.sh` + watermarked multi-line `result.example.json` |
| `benchmarks/run_ablation.py` & `BENCHMARK.md` | 18 deterministic adversarial fault-injection probes with No-Skill Baseline vs Observed v5.1.2 mapping |
| `tests/verify_skill.py` | 131 unit, JSON-schema, E2E & doc-consistency regression tests (offline, Linux/Windows/C-locale compatible) |
| `GITHUB_URL.txt` | Single-line public anonymous-accessible GitHub repository URL |

## 2. Quick Independent Verification Commands

```bash
# 1. Full unit, schema & E2E regression suite (131 tests)
python3 tests/verify_skill.py

# 2. 18-probe adversarial ablation benchmark (synthetic)
python3 benchmarks/run_ablation.py

# 3. Minimal offline end-to-end demo (pass optional dir to retain generated files)
bash examples/minimal/run_example.sh

# 4. Standalone verification of an existing output directory (no stray scripts in /app/output/)
python3 scripts/litqa.py check --work <work_dir> --out <out_dir>
```
