# Gain Verification & Fair Baseline Comparison Protocol (`literature-qa v4.0.0`)

This document defines how to verify quality, efficiency, and verifiability gains of `literature-qa` against a no-skill whiteboard baseline under identical runtime constraints.

## 1. Fair Comparison Protocol

Run the **same model**, **same input package** (`/input/case.json` + companion files), **same sandbox**, and **same budget** (64 requests, 16,384 output tokens incl. reasoning, 900 s, offline) in two isolated arms:
- **Whiteboard baseline**: receives only `/input/` and the task prompt (no skill files or scripts).
- **Skill arm**: mounts `literature-qa v4.0.0` at `/skills/literature-qa` (or `/skills/weekly-skill`).

Use held-out scientific papers not used during development. Official competition scores are determined solely by the platform's hidden Harbor evaluation suite.

## 2. Machine-Computable Gain Metrics (Emitted in `evidence_check.json` & `result.json`)

| Metric | Source Field | Whiteboard Failure Mode Addressed |
|---|---|---|
| **Contract & Survival Rate** | `status`, `contract_errors == []` | Output-token overflow (`max-tokens`) or truncated `>8 KB` raw `case.json` reads |
| **Sub-Question Coverage** | `answers[]` + zero `PART` / `MISSING` problems | Silently dropping `(b)`/`(c)` sub-parts or omitting unanswerable questions |
| **Verbatim Quote Grounding Rate** | `verification.verbatim / evidence_items`, `unverified == 0` | Paraphrased quotes, wrong `paragraph_id`, or partial numeric slices (`50 uL` in `150 uL`) |
| **Quote-Level Numeric Fidelity** | `numbers_untraced == 0`, `numbers_quote_missing == 0` | Rounding drift, unit drops, or citing a paragraph without the supporting numeric span |
| **Reproducible Arithmetic Provenance** | `recomputations[]` (`R1..Rk` with formula, delta, verdict) | Mental arithmetic errors on derived `%` changes, ratios, F1, `k/n`, or `t`/`CI` checks |
| **Verified Absence & Conflict Capture** | `absence_checks`, `conflicts_checked`, `coverage.method` | Unverified "not reported" claims, missed Abstract-vs-Table conflicts, or self-reported fake coverage |

## 3. Deterministic Offline Ablation Verification

Run the bundled 14-probe synthetic fault-injection suite (zero external dependencies, `< 3 s`):

```bash
python3 benchmarks/run_ablation.py
python3 tests/verify_skill.py
```

These scripts verify that each mechanism deterministically intercepts injected errors (dropped questions/sub-parts, fabricated quotes, partial numeric slices, wrong `paragraph_id`, reported numeric drift, false absences, table arithmetic errors, superscript mismatches, ungrounded quote numbers, calculation mismatches, placeholders, and regressed draft overwrites).
