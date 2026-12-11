# `literature-qa` v4.2.0 — Evidence-Anchored Scientific Literature QA Skill

A zero-dependency, offline-safe Agent Skill (`Python 3.9+` stdlib only) for answering multi-part scientific questions over paragraph-numbered research papers with machine-verified verbatim quotes, directional scientific calculation provenance (`R1..Rk`), 9-radar conflict/stat pre-screening, strict quote-level numeric grounding with verbatim hints, 4-tier epistemic stratification, and tamper-proof read coverage.

- **Version**: `4.2.0`
- **Target users**: Researchers, literature-review workflows, and autonomous coding/reading agents operating under strict token/step/time budgets (`64 req / 900 s / 16,384 tok / 8,192-byte tool-output pruning`).
- **Public repository**: `https://github.com/yourhoneypomelo-cell/literature-qa-skill`

## 1. Key Capabilities & Mechanism

| Pain Point in Plain LLM QA | `literature-qa v4.2.0` Mechanism |
|---|---|
| `SKILL.md` or long papers truncated by 8,192-byte pruners | `SKILL.md` strictly `<= 7.8 KB` UTF-8 (zero Step-1 pruning); `prep` prints `< 6.5 KB` digest with inline `TASK_MD` & `CHUNKS (N)`; `read 1..N` streams `<= 7.2 KB` UTF-8 byte-capped chunks (one per call) with 420s pace gating and tamper-proof `read_log.json` coverage |
| Single-turn 16,384-token crash & multi-turn rework spirals | Un-rushed 1-question heredoc + `final` in ONE bash call (`ans_1..N.json`), per-question named `patch_<qid>.json` overrides, and monotonic atomic best-checkpoint protection |
| Mental arithmetic, polarity & direction errors | Logged `litqa.py calc` stdlib engine (`pct_change --base --new`, `compare --lower-is-better`, `kn_pct`, `ratio`, `diff`, `f1`, `sum`, `mean`, `ci95`, Welch `t2`, `chi2_2x2`, AST `--expr`) exporting ONLY cited `R1..Rk` provenance into `result.json["recomputations"]` + `answers.md` |
| Subtle cross-section, table & statistical contradictions | 9-radar `prep` scanner (`scan.json`): `TABLE_NOTE_LINKS`, `ERRATA`, `LIMITATIONS`, `ORPHAN_NUMBERS`, `TABLE_SANITY` (F1), `KN_PCT_MISMATCH`, `CI_STAT_ANOMALY`, `CROSS_SECTION_DIFF`, `LOST_EQUATION` & `ACRONYM_CONFLICT` |
| Shifted quotes, superscript mismatches & unquoted numbers | Index-mapped lossless L1/L2 grounding (`cm^2`→`cm²`, `10^-3`→`10⁻³`), ordered multi-fragment `"frag1 ... frag2"` expanded into contiguous `L1_elided_part` spans, `>= 0.86` fuzzy snapping, double numeric boundary guard (`50 uL` rejected inside `150 uL`), and strict default `QUOTE` blocking with 1-line verbatim hints (plus opt-in `--auto-quote`) |
| Unverified absences, wrong attribution, or placeholder leaks | Re-executes `not_reported[].searched` regex (`ABSENCE_HIT` / `ABSENCE_UNSEARCHED`), checks third-party prose attribution (`ATTRIBUTION` w/ table/baseline zero-FP filter), hard-blocks `TODO/TBD/placeholder` (`PLACEHOLDER`), enforces 90 KB `result.json` cap & `sha256_16` source provenance |

## 2. Quick Start & Minimal Reproducible Demo

No external packages are required (`Python 3.9+` standard library; optional `pymupdf` or `pdftotext` only if an external companion `.pdf` is provided).

```bash
# Run the offline synthetic minimal example end-to-end
bash examples/minimal/run_example.sh

# Run the 106-case unit & end-to-end regression suite
python3 tests/verify_skill.py

# Run the 14-probe deterministic adversarial ablation suite
python3 benchmarks/run_ablation.py
```

### Live Sandbox Invocation (Harbor / CLI)

```bash
# 1. Index input, validate manifest, run 9-radar scan (scan.json), write early skeleton
python3 /skills/*/scripts/litqa.py prep

# 2. Read non-reference chunks sequentially (<= 7.2 KB each, one per call, logged to read_log.json)
python3 /skills/*/scripts/litqa.py read 1

# 3. Batch consistency/absence searches & logged deterministic calculations (R1..Rk)
python3 /skills/*/scripts/litqa.py grep 'regex'
python3 /skills/*/scripts/litqa.py calc --op pct_change --base 8.0 --new 12.4 --label "gain" --reported "55%" --source P4
python3 /skills/*/scripts/litqa.py show P4 --sents

# 4. Write one question per bash call via heredoc + immediately verify via `final`
cat > /app/work/litqa/ans_1.json <<'EOF'
{ ... }
EOF
python3 /skills/*/scripts/litqa.py final
```

## 3. Input, Output & Documentation Map

- **Inputs**: `/input/case.json` + optional referenced/companion `.json/.jsonl/.md/.txt/.csv/.tsv/.xml/.html/.tex/.docx/.pdf` under `/input/`.
- **Deliverables**: `/app/output/result.json` (primary, `<= 90 KB`), `/app/answers.json` (legacy mirror), `/app/output/answers.md` (w/ Recomputations Audit table), `/app/output/evidence_check.json`, `/app/output/evidence-links.csv`.
- **Specifications**: [`references/output-schema.md`](./references/output-schema.md) · [`references/output-schema.json`](./references/output-schema.json) · [`references/domain-rules.md`](./references/domain-rules.md) · [`references/gain_verification.md`](./references/gain_verification.md).

## 4. FAQ & Known Limitations

- **Does deterministic verification prove semantic entailment?** No. `litqa.py` guarantees verbatim source grounding, numeric-boundary integrity, reproducible calculation provenance, sub-part presence, absence regex re-execution, placeholder absence, and 9-radar pre-screening, while semantic reasoning remains guided by `SKILL.md`.
- **Are figures/images OCR'd?** No. This skill operates on supplied numbered text, tables, captions, and extractable companion text; it does not perform pixel-level figure OCR or online retrieval.
- **Are `examples/minimal/` or `benchmarks/` official scores?** No. Both use synthetic local inputs to verify interfaces and deterministic guardrails; official evaluation happens strictly on hidden platform cases.
