# Reviewer Guide — `literature-qa` v5.0.2

## 1. Architecture & File Map

| Component | Purpose |
|---|---|
| `SKILL.md` | Mount-agnostic 5-step Harbor protocol (`<= 7.0 KB` UTF-8 zero-pruning, `python3 /skills/*/scripts/litqa.py`), engineered for `64 req / 900 s / 16,384 tok` + `8,192 B` universal tool pruner with adaptive compact/long pacing |
| `scripts/litqa.py` | Zero-dependency CLI (`prep`, `read`, `show`, `grep`, `scan`, `template`, `final`, `check`): multi-file ingestion, `sha256_16` hashes, 5 high-SNR radars (`scan.json`) + `LOST_EQUATION`, inline `TASK_MD` / `CHUNKS` / adaptive `PACE` digest, `<= 7.2 KB` chunks w/ 420s pace gate, per-question `patch_<qid>.json` overrides, strict default `QUOTE` blocking w/ verbatim hint (opt-in `--auto-quote`), zero-FP attribution/placeholder/absence audits, monotonic checkpoint guard, clean multi-line `indent=1` JSON, and 6-file atomic emission |
| `scripts/guardrails.py` | Reusable stdlib runtime guardrails: strict JSON I/O, silent PDF/DOCX/XML/HTML/TeX extraction, dynamic `output_contract` adapter/validator, index-mapped L1/L2 superscript/LaTeX grounding, `L4_elided` contiguous expansion, line-isolated & structural-ref-aware `>= 0.86` fuzzy snap w/ table-row bleed block and double numeric boundary guard, bilingual zero-FP numeric tracer, recursive placeholder scanner, safe AST math |
| `templates/answer.template.json` | Synthetic single-question draft template showing all supported fields |
| `references/domain-rules.md` | 4-tier `basis`→`kind`, Table↔Footnote, conflict, and verified-absence rules |
| `references/output-schema.md` & `.json` | Human-readable field dictionary + formal JSON Schema Draft 2020-12 |
| `references/gain_verification.md` | Fair same-budget baseline comparison protocol & 6 machine-computable gain metrics |
| `examples/minimal/` | Self-contained 8-paragraph synthetic paper + 3 Chinese questions + 1-command demo `run_example.sh` + watermarked multi-line `result.example.json` |
| `benchmarks/run_ablation.py` | 14 deterministic adversarial fault-injection probes |
| `tests/verify_skill.py` | 109 unit, E2E & doc-consistency regression tests (offline, Linux/Windows/C-locale compatible) |
| `GITHUB_URL.txt` | 2-line public anonymous-accessible GitHub repo URL + `SKILL.md` entry path |

## 2. Quick Independent Verification Commands

```bash
# 1. Full unit & E2E regression suite (109 tests)
python3 tests/verify_skill.py

# 2. 14-probe adversarial ablation benchmark (synthetic)
python3 benchmarks/run_ablation.py

# 3. Minimal offline end-to-end demo
bash examples/minimal/run_example.sh
```
