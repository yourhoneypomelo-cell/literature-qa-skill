# Reviewer Guide — `literature-qa` v3.3.0

## 1. Architecture & File Map

| Component | Purpose |
|---|---|
| `SKILL.md` | Mount-agnostic 5-step Harbor agent protocol (`<= 7.0 KB` UTF-8 zero-pruning, `python3 /skills/*/scripts/litqa.py`), engineered for `64 req / 900 s / 16,384 tok` + `8,192 B` tool-pruner limits |
| `scripts/litqa.py` | Unified zero-dependency CLI (`prep`, `read`, `show`, `grep`, `final`, `check`): multi-file `/input/` ingestion, manifest gap checks, 5-radar conflict/table/errata scanner, `<= 6,800 B` UTF-8 chunks, dual `evidence`/`refs` grounding, hard quote-level `QUOTE` enforcement, sub-second auto-repair, and clean 5-file emission |
| `scripts/guardrails.py` | Reusable stdlib runtime guardrails: strict JSON I/O, silent PDF/DOCX/XML/HTML/TeX extraction, dynamic `output_contract` adapter & validator, fast verbatim + 5-level lossless quote grounding w/ double numeric boundary guard, low-FP EN/ZH numeric tracer, safe AST eval |
| `templates/answer.template.json` | Filled synthetic single-question draft template showing every supported field |
| `references/domain-rules.md` | Detailed 4-tier `basis`→`kind`, No Passive-in-Quote, Table↔Footnote, conflict, and absence rules |
| `references/output-schema.md` | Complete I/O field dictionary for all generated deliverables |
| `examples/minimal/` | Self-contained 8-paragraph synthetic paper + 3 multi-part Chinese questions + 1-command demo `run_example.sh` + illustrative `result.example.json` |
| `benchmarks/run_ablation.py` | 10 deterministic adversarial fault-injection probes proving every guardrail works |
| `tests/verify_skill.py` | 76 unit & end-to-end regression tests (offline, Linux/Windows/C-locale compatible) |
| `GITHUB_URL.txt` | Public anonymous-accessible GitHub repository URL |

## 2. Quick Independent Verification Commands

```bash
# 1. Full unit & E2E test suite (76 tests)
python3 tests/verify_skill.py

# 2. 10-probe adversarial ablation benchmark (synthetic)
python3 benchmarks/run_ablation.py

# 3. Minimal offline end-to-end demo
bash examples/minimal/run_example.sh
```
