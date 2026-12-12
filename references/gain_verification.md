# Gain Verification & Fair Baseline Comparison Protocol (`literature-qa v5.1.2`)

This document defines how to verify quality, efficiency, and verifiability gains of `literature-qa` against a no-skill whiteboard baseline under identical runtime constraints.

## 1. Fair Comparison Protocol

Run the **same model**, **same input package** (`/input/case.json` + companion files), **same sandbox**, and **same budget** (64 requests, 16,384 output tokens incl. reasoning, 900 s, offline) in two isolated arms:
- **Whiteboard baseline**: receives only `/input/` and the task prompt (no skill files or scripts).
- **Skill arm**: mounts `literature-qa v5.1.2` at `/skills/literature-qa` (or `/skills/weekly-skill`).

Use held-out scientific papers not used during development. Official competition scores are determined solely by the platform's hidden Harbor evaluation suite.

## 2. Machine-Computable Gain Metrics (Emitted in `evidence_check.json` & `result.json`)

| Rubric Dimension | Metric | Source Field | Whiteboard Failure Mode Addressed |
|---|---|---|---|
| **R01 / R12 Survival** | **Contract & Survival Rate** | `status`, `contract_errors == []` | Output-token overflow (`max-tokens`) or truncated `>8 KB` raw `case.json` reads |
| **R01 / R03 Coverage** | **Sub-Question & Cite Parity** | `answers[]`, zero `PART` / `MISSING` / `CITE_PARITY` / `UNANSWERED_SYNC` problems | Dropping `(b)`/`(c)` sub-parts, cross-question citation siloing, or omitting `unanswered_parts[]` |
| **R02 / R04 Grounding** | **Verbatim Quote Grounding Rate** | `verification.verbatim / evidence_items`, `unverified == 0` | Paraphrased quotes, wrong `paragraph_id`, or partial numeric slices (`50 uL` in `150 uL`) |
| **R02 / R05 Accuracy** | **Numeric, Polarity & Math Fidelity** | `numbers_untraced == 0`, `numbers_quote_missing == 0`, zero `POLARITY`/`MATH` problems | Rounding drift, unit drops, reversed increase/decrease direction, or arithmetic/scale blunders |
| **R04 / R07 Verifiability** | **Line-Safe Fuzzy, Multi-Line JSON & Audit Trail** | `quote_repaired`, `unverified == 0`, multi-line `result.json`, `answers.md`, `evidence-links.csv` | Adjacent table-row bleed during fuzzy snap, unreadable 1-line JSON, or missing conflict quotes/coverage |
| **R06 Automated Efficiency & Rework Cost** | **Execution Latency, Request Steps, Rework & Quote Accuracy** | `evidence_check.json:elapsed_s`, Harbor harness `model_requests`/`tool_calls`, `len(repairs)`, `open_problems == 0`, `verbatim / evidence_items` | Multi-turn ad-hoc parsing retries, wasted `ls`/`cat` exploration, and post-error rework loops. *(Note: these are strictly automated execution/verification proxy metrics — never claimed as manual human verification time.)* |
| **R13 Exceptions & Conflicts** | **Verified Absence & Conflict Capture** | `absence_checks`, `conflicts_checked`, `coverage.method`, `material_warnings` | Unverified "not reported" claims, missed Abstract-vs-Table conflicts, or self-reported fake coverage |

## 3. Deterministic Offline Ablation Verification

Run the bundled 18-probe synthetic fault-injection suite and 131-test regression suite (zero external dependencies):

```bash
python3 benchmarks/run_ablation.py
python3 tests/verify_skill.py
```

These scripts verify that each mechanism deterministically intercepts injected errors (dropped questions/sub-parts, fabricated quotes, partial numeric slices, wrong `paragraph_id`, reported numeric drift, false absences, table arithmetic errors, superscript mismatches, ungrounded quote numbers, adjacent table-row bleed & multi-line JSON formatting, placeholders, case-instruction/radar detection, polarity/inline-math/cite-parity/unanswered-sync faults, descriptive contract deduplication/CSV status sync, and regressed draft overwrites) where an unassisted baseline provides 0/18 deterministic fault interception.
