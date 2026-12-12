# `literature-qa` v5.1.2 — Evidence-Anchored Scientific Literature QA Skill

A lean, zero-dependency, offline-safe Agent Skill (`Python 3.9+` stdlib only) for answering multi-part scientific questions over paragraph-numbered research papers with machine-verified verbatim quotes, 5 core + 3 silent-when-clean conflict/table/errata/statistical radars, deterministic polarity/inline-math/cite-parity/unanswered-sync guards, 4-tier epistemic stratification, adaptive compact/long pacing, and clean multi-line JSON + Markdown delivery.

- **Version**: `5.1.2`
- **License**: `MIT`
- **Public repository**: `https://github.com/yourhoneypomelo-cell/literature-qa-skill`

## 1. Target Users & Application Scenarios

- **Target users**: Domain researchers (materials, chemistry, biomedicine, ML, environmental science), systematic-review curators, peer-reviewers checking manuscript claims, and autonomous coding/reading agents running under strict step/token/time budgets (`64 req / 900 s / 16,384 tok/reply / 8,192 B tool-output pruning`).
- **Primary scenarios**:
  1. Multi-part scientific paper QA with mandatory verbatim provenance (`[paragraph_id]` + exact quote).
  2. Quantitative data extraction across dense tables, footnotes, errata, and statistical grouping superscripts (`a/b/ab`).
  3. Cross-section conflict auditing (Abstract vs Table/Methods/Discussion) and verifiable absence checks ("was X tested/reported?").
  4. Offline reproducible auditing of structured JSON + Markdown + CSV evidence matrices without external APIs or pip installs.

## 2. Key Capabilities & Mechanism

| Pain Point in Plain LLM QA | `literature-qa v5.1.2` Mechanism |
|---|---|
| `SKILL.md` or long papers truncated by 8,192-byte pruners | `SKILL.md` strictly `<= 7.0 KB` UTF-8 (zero Step-1 pruning); `prep` prints `<= 7.4 KB` UTF-8 digest with `CASE_INSTRUCTION`, `TASK_MD`, radars, `CHUNKS (N)` & adaptive `PACE` (middle-trimming `SECTION MAP` first so radars/chunks are never cut); `read 1..N` streams `<= 7.2 KB` chunks with 420s pace gating and tamper-proof `read_log.json` |
| Wasted turns on compact papers or 16k overflow on long papers | Adaptive `PACE`: compact (`<= 4` chunks, target 12–16 req) and long (`> 4` chunks, target 16–24 req) write **1 question/turn + immediate `final`** (never parallel `ans_1+ans_2`), catching errors per question with `patch_<qid>.json` overrides and monotonic best-checkpoint protection |
| Subtle table, footnote, errata, negative-control & statistical traps | 5 core + 3 silent-when-clean `prep` radars (`scan.json`): `TABLE_NOTE_LINKS`, `ERRATA`, `LIMITATIONS`, `ORPHAN_NUMBERS`, `TABLE_SANITY` (F1 harmonic-mean), `NEG_CONTROL/OMISSION_RATIONALE`, `STAT_GROUPS/UNIT_SCALES`, `BOUNDS_AND_DF` (reversed CI / `F(df1,df2)` vs `N`), plus `LOST_EQUATION` warning |
| Shifted quotes, table-row bleed, polarity flips & silent schema drift | Lossless L1/L2 grounding (`cm^2`→`cm²`, `10^-3`→`10⁻³`), `"a ... b"` expansion to contiguous `L1_elided_part`, line-isolated structural-ref-aware `>= 0.86` fuzzy snap, double numeric boundary guard (`50 uL` rejected in `150 uL`), plus blocking `QUOTE` (with verbatim hint; opt-in `--auto-quote`), `POLARITY`, `MATH` (inline arithmetic), `CITE_PARITY`, `UNANSWERED_SYNC`, `NOEVIDENCE`, and `PLACEHOLDER` guards |
| Unverified absences, wrong attribution, or bloated/unreadable JSON | Re-executes `not_reported[].searched` (`ABSENCE_HIT` / `REGEX_NOISE` / `ABSENCE_UNSEARCHED`), checks attribution (`ATTRIBUTION` w/ table/baseline zero-FP filter), avoids descriptive-contract duplicate aliasing (`top.claim`), deduplicates `location[]`, and emits clean multi-line `indent=1` `result.json` + auditable `answers.md` & reconciled `evidence-links.csv` |

## 3. Quick Start & Standalone / Sandbox Invocation

No external packages are required (`Python 3.9+` standard library; optional `pymupdf` or `pdftotext` only if an external companion `.pdf` is provided).

```bash
# 1. Run the offline synthetic minimal example end-to-end (pass optional output dir to keep artifacts)
bash examples/minimal/run_example.sh

# 2. Run the 131-case unit, schema & end-to-end regression suite
python3 tests/verify_skill.py

# 3. Run the 18-probe deterministic adversarial ablation suite
python3 benchmarks/run_ablation.py
```

### Live Sandbox Invocation (Harbor / CLI)

Mount-agnostic glob `/skills/*/scripts/litqa.py` works under `/skills/literature-qa`, `/skills/weekly-skill`, or any custom mount:

```bash
# Step 1: Index input, print CASE_INSTRUCTION / TASK_MD / radars / CHUNKS / PACE, write early skeleton
python3 /skills/*/scripts/litqa.py prep

# Step 2: Read non-reference chunks sequentially (<= 7.2 KB each, one per call, logged to read_log.json)
python3 /skills/*/scripts/litqa.py read 1

# Step 3: Batch grep (-i/-E/-F supported), show ID[@seg], and inline arithmetic checks
python3 /skills/*/scripts/litqa.py grep -i 'regex'
python3 /skills/*/scripts/litqa.py show P4 --sents
python3 -c 'print(round((12.4 - 8.0) / 8.0 * 100, 2))'

# Step 4: Write 1 question/turn to /app/work/litqa/ans_1.json..ans_N.json + run `final` immediately
python3 /skills/*/scripts/litqa.py final

# Independent verification of any existing result.json (checks contract, enums, claim & conflict quotes)
python3 /skills/*/scripts/litqa.py check
```

### Standalone Local CLI, Environment Variables & Module Reuse

- **Custom paths**: `prep` accepts `--input <dir> --case <case.json> --work <work_dir> --out <out_dir>`; `final` and `check` accept `--work <work_dir> --out <out_dir>` (`check` also accepts `--result <path>`). Environment overrides: `LITQA_INPUT`, `LITQA_WORK`, `LITQA_OUT`:

```bash
python3 scripts/litqa.py prep --input examples/minimal --work /tmp/litqa_work --out /tmp/litqa_out
python3 scripts/litqa.py check --work /tmp/litqa_work --result examples/minimal/result.example.json
```
- **Per-question patches (`patch_<qid>.json`)**: write `/app/work/litqa/patch_Q1.json` supporting `claims`, `replace_claims` (`{"Q1-C1": {"evidence": [...]}}`), `add_claims`, `delete_claims`, `status`, `answer`, `conditions`, `add_conditions`, `not_reported`, `add_not_reported`, `unanswered_parts`, `add_unanswered_parts`, `conflicts`, `add_conflicts`.
- **Reusable evidence groups (`@group` & `P12:2`)**: place shared quotes in `/app/work/litqa/source_groups.json` as either `{"paragraph_id": "P5", "quote": "..."}` objects or `"P5:1"` sentence refs, and reference via `"refs": ["@group_name", "P4:1"]`.
- **Reusing `scripts/guardrails.py` in other skills**: `scripts/guardrails.py` is standalone and importable in any Python 3.9+ QA/extraction/auditing skill:

```python
from scripts.guardrails import ground_quote_in_paragraph, extract_claim_numbers_zero_fp, read_json_strict
hit = ground_quote_in_paragraph("mobility reached 1.4 \\times 10^-3 cm^2", "mobility reached 1.4 × 10⁻³ cm²")
assert hit["matched"] and hit["verified"] == "verbatim"
```

## 4. Deliverables & Documentation Map (5 Atomic Deliverables)

- **Inputs**: `/input/case.json` + optional referenced/companion `.json/.jsonl/.md/.txt/.csv/.tsv/.xml/.html/.tex/.docx/.pdf` under `/input/`.
- **5 Atomic Deliverables**:
  1. `/app/output/result.json` — primary clean multi-line `indent=1` structured JSON (contract-adapted);
  2. `/app/answers.json` — legacy contract mirror synchronized atomically with `result.json`;
  3. `/app/output/answers.md` — human- and evaluator-readable Markdown report (Q&A, indented quotes, full dual-side conflict quotes, read/unread coverage, material warnings, verification summary);
  4. `/app/output/evidence_check.json` — self-identifying verification ledger (`case_id`, `paper_id`, `status`, `elapsed_s`, `stats`, `problems`, `advisories`, `repairs`, `contract_errors`);
  5. `/app/output/evidence-links.csv` — flat 12-column claim-to-quote traceability matrix with reconciled question `status`.
- **Independent checker**: `python3 /skills/*/scripts/litqa.py check` (no stray `.py` files emitted into `/app/output/`).
- **Specifications**: [`references/output-schema.md`](./references/output-schema.md) · [`references/output-schema.json`](./references/output-schema.json) · [`references/domain-rules.md`](./references/domain-rules.md) · [`references/gain_verification.md`](./references/gain_verification.md) · [`benchmarks/BENCHMARK.md`](./benchmarks/BENCHMARK.md).

## 5. Failure Handling & Troubleshooting

| Signal / Condition | Meaning | Automated Handling & Next Action |
|---|---|---|
| `input_error` (0 paragraphs / corrupt `case.json`) | Unreadable or empty input | Writes honest `status: "input_error"` skeleton; never fabricates answers or citations |
| `WARNING input_gap` | `paragraph_manifest` lists missing IDs or unreadable companion | Logged in `coverage.material_warnings` & `uncertainties`; cite available paragraphs and list affected parts in `unanswered_parts[]` |
| `QUOTE` / `NUMBER` / `FAILED` | Unverified quote or reported number absent from attached quote | `final` prints exact offending `claim_id` + 1-line verbatim source hint; repair via `ans_k.json` or `patch_<qid>.json` (`<= 2` loops) |
| `POLARITY` / `MATH` | Directional verb contradicts numeric transition (`A -> B`) or inline formula mismatches RHS | Blocks `DONE` before delivery; re-verify direction/values via `show ID` / `python3 -c` and patch |
| `CITE_PARITY` / `UNANSWERED_SYNC` / `NOEVIDENCE` | Prose cites `P#` absent from `claims[].evidence[]`, `partial` `not_reported` missing from `unanswered_parts[]`, or empty `evidence[]` | Blocks `DONE` with pinpoint `qid`/`claim_id`; attach verbatim quote or itemize missing part |
| `PLACEHOLDER` | Draft contains `TODO`/`TBD`/`placeholder` outside verbatim quotes | Hard-blocked before `DONE`; replace with verified content or explicit `not_reported` |
| `[PACE] BLOCK` (`t >= 420s` & 0 drafts) | Read budget risk on long papers | Redirects agent from further `read` calls to drafting `ans_1.json` immediately (`--force` available) |
| `GUARD: monotonic_guard_preserved` | Later draft has JSON errors or fewer drafted questions than `best_checkpoint` | Preserves prior cleaner `/app/output/result.json` intact while reporting exact `DRAFT` errors |

## 6. Transferable Engineering Lessons

1. **Defend universal 8 KB tool-output pruners from Step 1**: keep `SKILL.md <= 7.0 KB`, stream chunks `<= 7.2 KB`, and middle-trim low-priority digest tables first so radars, chunk maps, and pacing hints are never silently truncated.
2. **Prevent 16k output-token crashes by construction**: enforce 1-question/turn drafting with immediate per-question `final` assembly and concise verbatim quotes covering every reported number instead of monolithic single-turn JSON generation.
3. **Separate deterministic provenance from LLM semantics**: let stdlib Python handle indexing, verbatim snapping, numeric boundary checks, polarity/math checks, and tamper-proof coverage logging while reserving LLM context for scientific judgment.
4. **Guard against check-induced false positives**: mask structural indices (`Table 1`/`表2`/`[12]`) and chemical formulas (`Na2SO4`), isolate fuzzy snapping within single lines so table rows never bleed, and keep specialized radars silent (0 bytes) when clean.

## 7. FAQ & Known Limitations

- **Does deterministic verification prove semantic entailment?** No. `litqa.py` guarantees verbatim source grounding, numeric-boundary integrity, line-safe fuzzy snapping, directional/inline-math consistency, sub-part presence, absence regex re-execution, and radar pre-screening; semantic synthesis remains guided by `SKILL.md`.
- **Are figures/images OCR'd?** No. This skill operates on supplied numbered text, tables, captions, and extractable companion text; it does not perform pixel-level figure OCR or live web retrieval.
- **Are `examples/minimal/` or `benchmarks/` official scores?** No. Both use synthetic local inputs to verify interfaces and deterministic guardrails; official evaluation happens strictly on hidden platform cases.
