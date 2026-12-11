# `literature-qa` v5.0.3 — Evidence-Anchored Scientific Literature QA Skill

A lean, zero-dependency, offline-safe Agent Skill (`Python 3.9+` stdlib only) for answering multi-part scientific questions over paragraph-numbered research papers with machine-verified verbatim quotes, 5 high-SNR conflict/table/errata/limitation radars, line-safe & structural-ref-aware fuzzy snapping, strict quote-level numeric grounding with verbatim hints, 4-tier epistemic stratification, adaptive compact/long pacing, and clean multi-line JSON delivery.

- **Version**: `5.0.3`
- **Target users**: Researchers, literature-review workflows, and autonomous coding/reading agents operating under strict token/step/time budgets (`64 req / 900 s / 16,384 tok / 8,192-byte tool-output pruning`).
- **Public repository**: `https://github.com/yourhoneypomelo-cell/literature-qa-skill`

## 1. Key Capabilities & Mechanism

| Pain Point in Plain LLM QA | `literature-qa v5.0.3` Mechanism |
|---|---|
| `SKILL.md` or long papers truncated by 8,192-byte pruners | `SKILL.md` strictly `<= 7.0 KB` UTF-8 (zero Step-1 pruning); `prep` prints `< 6.5 KB` digest with inline `TASK_MD`, `CHUNKS (N)` & adaptive `PACE`; `read 1..N` streams `<= 7.2 KB` UTF-8 chunks (one per call) with 420s pace gating and tamper-proof `read_log.json` coverage |
| Wasted turns on compact papers or 16k overflow on long papers | Adaptive `PACE`: compact papers (`<= 4` chunks) finish in `12–16` req (1 question/call + `final`, never punting conditions); long papers (`> 4` chunks) finish in `16–24` req via heredoc + `final`, with named per-question `patch_<qid>.json` overrides and monotonic best-checkpoint protection |
| Subtle table, footnote, errata & missing-equation traps | 5 high-SNR `prep` radars (`scan.json`): `TABLE_NOTE_LINKS`, `ERRATA`, `LIMITATIONS`, `ORPHAN_NUMBERS`, `TABLE_SANITY` (F1 harmonic-mean check), plus `LOST_EQUATION` (`material_limit`) warning; inline `python3 -c` arithmetic inside sweep calls avoids mental math without extra turns |
| Shifted quotes, superscripts, table-row bleed & unquoted numbers | Lossless L1/L2 grounding (`cm^2`→`cm²`, `10^-3`→`10⁻³`), ordered `"frag1 ... frag2"` expanded to contiguous `L1_elided_part` spans, line-isolated `>= 0.86` fuzzy snapping (structural-ref-aware for `[12]`/`Eq. (2)` while blocking adjacent table-row bleed), double numeric boundary guard (`50 uL` rejected inside `150 uL`), and strict default `QUOTE` blocking with 1-line verbatim hints (plus opt-in `--auto-quote`) |
| Unverified absences, wrong attribution, or unreadable minified JSON | Re-executes `not_reported[].searched` regex (`ABSENCE_HIT` / `ABSENCE_UNSEARCHED`), checks third-party prose attribution (`ATTRIBUTION` w/ table/baseline zero-FP filter), hard-blocks `TODO/TBD` (`PLACEHOLDER`), preserves full verbatim `evidence[]` in both `answers[].claims[]` and top-level `claims[]`, and always emits clean multi-line `indent=1` `result.json` with `sha256_16` source provenance |

## 2. Quick Start & Minimal Reproducible Demo

No external packages are required (`Python 3.9+` standard library; optional `pymupdf` or `pdftotext` only if an external companion `.pdf` is provided).

```bash
# Run the offline synthetic minimal example end-to-end
bash examples/minimal/run_example.sh

# Run the 109-case unit & end-to-end regression suite
python3 tests/verify_skill.py

# Run the 14-probe deterministic adversarial ablation suite
python3 benchmarks/run_ablation.py
```

### Live Sandbox Invocation (Harbor / CLI)

```bash
# 1. Index input, validate manifest, run 5 high-SNR radars (scan.json), write early skeleton
python3 /skills/*/scripts/litqa.py prep

# 2. Read non-reference chunks sequentially (<= 7.2 KB each, one per call, logged to read_log.json)
python3 /skills/*/scripts/litqa.py read 1

# 3. Batch consistency/absence searches & inline arithmetic checks in 1–2 calls
python3 /skills/*/scripts/litqa.py grep 'regex'
python3 /skills/*/scripts/litqa.py show P4 --sents
python3 -c 'print(round((12.4 - 8.0) / 8.0 * 100, 2))'

# 4. Write draft(s) via heredoc + immediately verify via `final`
cat > /app/work/litqa/ans_1.json <<'EOF'
{ ... }
EOF
python3 /skills/*/scripts/litqa.py final
```

## 3. Input, Output & Documentation Map

- **Inputs**: `/input/case.json` + optional referenced/companion `.json/.jsonl/.md/.txt/.csv/.tsv/.xml/.html/.tex/.docx/.pdf` under `/input/`.
- **Deliverables**: `/app/output/result.json` (primary, clean multi-line `indent=1` JSON), `/app/answers.json` (legacy mirror), `/app/output/answers.md`, `/app/output/evidence_check.json`, `/app/output/evidence-links.csv`, `/app/output/verify_qa.py`.
- **Specifications**: [`references/output-schema.md`](./references/output-schema.md) · [`references/output-schema.json`](./references/output-schema.json) · [`references/domain-rules.md`](./references/domain-rules.md) · [`references/gain_verification.md`](./references/gain_verification.md).

## 4. FAQ & Known Limitations

- **Does deterministic verification prove semantic entailment?** No. `litqa.py` guarantees verbatim source grounding, numeric-boundary integrity, line-safe fuzzy snapping, sub-part presence, absence regex re-execution, placeholder absence, and 5-radar pre-screening, while semantic reasoning remains guided by `SKILL.md`.
- **Are figures/images OCR'd?** No. This skill operates on supplied numbered text, tables, captions, and extractable companion text; it does not perform pixel-level figure OCR or online retrieval.
- **Are `examples/minimal/` or `benchmarks/` official scores?** No. Both use synthetic local inputs to verify interfaces and deterministic guardrails; official evaluation happens strictly on hidden platform cases.
