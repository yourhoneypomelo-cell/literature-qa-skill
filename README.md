# `literature-qa` v3.3.0 — Evidence-Anchored Scientific Literature QA Skill

A zero-dependency, offline-safe Agent Skill (`Python 3.9+` stdlib only) for answering multi-part scientific questions over paragraph-numbered research papers with machine-verified verbatim quotes, quote-level numeric grounding, condition preservation, 4-tier epistemic stratification, conflict detection, and tamper-proof read coverage.

- **Version**: `3.3.0`
- **Target users**: Researchers, literature-review workflows, and autonomous coding/reading agents operating under strict token/step/time budgets (`64 req / 900 s / 16,384 tok / 8,192-byte tool-output pruning`).
- **Public repository**: `https://github.com/yourhoneypomelo-cell/literature-qa-skill`

## 1. Key Capabilities & Mechanism

| Pain Point in Plain LLM QA | `literature-qa v3.3.0` Mechanism |
|---|---|
| `SKILL.md` or long papers truncated by 8,192-byte pruners | `SKILL.md` strictly `<= 7.0 KB` UTF-8 (zero Step-1 pruning); `prep` prints `< 6 KB` digest; `read 1..N` streams `<= 6.8 KB` UTF-8 byte-capped chunks (one per call) and logs exact paragraph coverage |
| Single-turn 16,384-token truncation crash | Per-question draft files (`/app/work/litqa/ans_*.json`, one per reply, atomic claims) + optional compact `refs` (`P12:2`, `@group`) |
| Subtle internal & arithmetic contradictions | 5-radar `prep` watchlist: Abstract/Conclusion orphan numbers, Table `Precision/Recall/F1` sanity, strictly scoped Table↔Footnote links, Errata, Limitations |
| Hallucinated/shifted quotes & unquoted numbers | Fast `O(len)` cross-corpus verbatim ID auto-repair (`< 0.15 s` on 60 KB papers) + 5-level lossless quote grounding w/ double-sided numeric boundary guard (`50 uL` rejected inside `150 uL`), `>= 0.86` fuzzy snapping, hard quote-level `QUOTE` blocking check, and low-FP EN/ZH numeric tracing (`8x`/`2.22x`/`32k`/sentence-end integers) |
| Unverified "not reported" claims | Re-executes every `not_reported[].searched` regex against non-reference paragraphs and flags `ABSENCE_HIT` on non-limitation body matches |
| Path/contract mismatches in sandboxes | Mount-agnostic `/skills/*/scripts/litqa.py`, companion multi-format reader, dynamic `output_contract` adapter, early skeleton checkpoint, and clean 5-file atomic delivery (`result.json`, `/app/answers.json`, `answers.md`, `evidence_check.json`, `evidence-links.csv`) |

## 2. Quick Start & Minimal Reproducible Demo

No external packages are required (`Python 3.9+` standard library; optional `pymupdf` or `pdftotext` only if an external companion `.pdf` is provided).

```bash
# Run the offline synthetic minimal example end-to-end
bash examples/minimal/run_example.sh

# Run the 76-case unit & end-to-end regression suite
python3 tests/verify_skill.py

# Run the 10-probe deterministic adversarial ablation suite
python3 benchmarks/run_ablation.py
```

### Live Sandbox Invocation (Harbor / CLI)

```bash
# 1. Index input, validate manifest, run 5-radar watchlist, write early skeleton
python3 /skills/*/scripts/litqa.py prep

# 2. Read all non-reference chunks sequentially (<= 6.8 KB each, one per call, logged to read_log.json)
python3 /skills/*/scripts/litqa.py read 1

# 3. Run targeted consistency/premise/absence searches or inspect full tables
python3 /skills/*/scripts/litqa.py grep 'regex'
python3 /skills/*/scripts/litqa.py show P4 --sents

# 4. Write /app/work/litqa/ans_1.json, ans_2.json, ... (one question per turn)
#    See templates/answer.template.json for exact shape.

# 5. Merge, ground/repair quotes, enforce QUOTE & NUMBER tracing, verify parts/conflicts/absences, emit clean deliverables
python3 /skills/*/scripts/litqa.py final
```

## 3. Input & Output Summary

- **Inputs**: `/input/case.json` + optional referenced/companion `.json/.jsonl/.md/.txt/.csv/.tsv/.xml/.html/.tex/.docx/.pdf` under `/input/`.
- **Deliverables**: `/app/output/result.json` (primary), `/app/answers.json` (legacy mirror), `/app/output/answers.md`, `/app/output/evidence_check.json`, `/app/output/evidence-links.csv`.
- Detailed field dictionary: [`references/output-schema.md`](./references/output-schema.md).
- Epistemic & evidence rules: [`references/domain-rules.md`](./references/domain-rules.md).

## 4. FAQ & Known Limitations

- **Does deterministic verification prove semantic entailment?** No. `litqa.py` guarantees verbatim source grounding, numeric-boundary integrity, sub-part presence, absence regex re-execution, and arithmetic sanity on structured tables, while semantic reasoning (causal scope, author attribution, premise critique) remains guided by `SKILL.md` and evaluated on full answers.
- **Are figures/images OCR'd?** No. This skill operates on supplied numbered text, tables, captions, and extractable companion text; it does not perform pixel-level figure OCR or online retrieval.
- **Are `examples/minimal/` or `benchmarks/` official scores?** No. Both use synthetic local inputs to verify interfaces and deterministic guardrails; official evaluation happens strictly on hidden platform cases.
