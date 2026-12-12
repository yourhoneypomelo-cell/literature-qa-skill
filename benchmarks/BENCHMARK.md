# Adversarial Ablation Benchmark (`benchmarks/run_ablation.py`)

> **Transparency Notice**: All 18 probes operate strictly on synthetic demonstration data (`examples/minimal/case.json`) and local controlled fault injections. They verify deterministic guardrail efficacy and are **not** official hidden Harbor cases or official contest scores.

## Purpose & Baseline-vs-Skill Ablation Evidence (R07, R10)

Plain LLM literature QA (no-skill baseline) provides **0/18** deterministic interception of silent scientific, provenance, or contract faults—frequently emitting structurally valid JSON that still contains dropped sub-parts, shifted paragraph IDs, partial numeric slices, polarity/math errors, unverified absences, or table arithmetic errors. `benchmarks/run_ablation.py` injects 18 controlled faults and verifies that `literature-qa v5.1.2` deterministically intercepts or losslessly heals **18/18** without losing deliverables:

| Probe | Target Rubric | Injected Fault | Baseline (No Skill) | Observed `literature-qa v5.1.2` Result (`18/18 PASS`) |
|---|---|---|---|---|
| `P01_dropped_question` | R01, R12 | Delete `ans_3.json` | Silent missing Q3 (0 checks) | **PASS** — emits `MISSING answer draft for Q3`, inserts honest `partial` placeholder, keeps Q1/Q2 intact |
| `P02_missing_subpart` | R01, R03 | Drop part `(b)` claims from `Q1` | Silent dropped sub-part | **PASS** — emits `PART Q1(b)` and lowers `Q1` status from `answered` to `partial` |
| `P03_fabricated_quote` | R02, R04 | Replace quote with fabricated text | Unchecked hallucinated quote | **PASS** — marks `verified="NOT_FOUND"`, emits `FAILED`, lowers `Q1` status to `partial` |
| `P04_partial_number_slice` | R02, R04 | Slice `"50 uL"` from `"150 uL"` | Naive substring falsely passes | **PASS** — rejected by double-sided numeric boundary guard (`NOT_FOUND` + `FAILED`) |
| `P05_wrong_pid_autorepair` | R04, R06 | Cite `P2` for a quote living in `P6` | Broken citation locator | **PASS** — auto-relocates `paragraph_id` to `P6` (`verbatim_id_repaired`), logs repair |
| `P06_fuzzy_quote_snap` | R04, R06 | Minor wording typo (`>= 0.86`) | Unrepaired misquote | **PASS** — auto-snaps to exact verbatim source text (`repaired_to_source`), preserves numbers |
| `P07_reported_number_drift` | R02, R05 | Mutate `12.4` → `19.7` in `measured` claim | Silent numeric hallucination | **PASS** — emits `NUMBER Q1-C1: 19.7` while allowing CN structural indices (`表1`/`第2节`) |
| `P08_false_absence_claim` | R02, R13 | Claim `"Na2SO4"` is `not_reported` | Unverified false absence | **PASS** — re-runs regex across body, populates `search_hits`, emits `ABSENCE_HIT` advisory |
| `P09_table_f1_conflict_radar` | R02, R08 | Inject P=0.80, R=0.70, F1=0.95 table row | Missed table math conflict | **PASS** — `prep` flags `CHECK TABLE_SANITY` harmonic-mean inconsistency automatically |
| `P10_manifest_input_gap` | R12, R13 | List missing `P99` in `paragraph_manifest` | Unnoticed missing section | **PASS** — `prep` flags `WARNING input_gap` and records gap in `coverage.material_warnings` & `uncertainties` |
| `P11_superscript_quote_norm` | R04, R09 | Write `0.08 cm^2` / `10^-3` vs `0.08 cm²` / `10⁻³` | False quote mismatch / retry | **PASS** — index-mapped L2 matches verbatim and slices back exact original `0.08 cm²` / `10⁻³` |
| `P12_quote_num_guard_and_hint` | R02, R04 | Omit `1000` from quote while `P2` contains it | Unquoted claim number | **PASS** — default `--strict` blocks `QUOTE` + 1-line verbatim hint (`rc=1`); opt-in `--auto-quote` heals (`rc=0`) |
| `P13_line_safe_fuzzy_and_multiline_json` | R04, R09 | Omit `[12]` citation in typo quote vs bleed across table newline | Row-bleed corruption / 1-line JSON | **PASS** — structural-ref-aware fuzzy snap heals `[12]` cleanly, blocks adjacent-row bleed, keeps multi-line JSON |
| `P14_placeholder_and_monotonic_guard` | R12, R13 | Corrupt `ans_2.json`, then inject `"TBD"` | Clobbers prior clean output | **PASS** — monotonic guard preserves prior clean `result.json`; recursive scanner blocks `PLACEHOLDER` |
| `P15_case_instruction_and_silent_radars` | R01, R08 | Inject `task_instruction`, 2-col stat letters, reversed CI, `F(2,85)>N=30`, LOD omission | Missed case instruction & anomalies | **PASS** — `prep` surfaces `CASE_INSTRUCTION`, `NEG_CONTROL/OMISSION_RATIONALE`, `STAT_GROUPS/UNIT_SCALES`, `BOUNDS_AND_DF` |
| `P16_polarity_and_inline_math_guards` | R02, R09 | Inject `"从 12.4 升高至 8.0"` + `(12.4-8.0)/8.0×100%=+5.5%` | Unchecked direction/math flip | **PASS** — `final` hard-blocks `POLARITY Q1-C2` and `MATH Q1-C2` before delivery |
| `P17_cite_parity_and_unanswered_sync` | R01, R03, R13 | Cite `P7` in Q1 `conditions` without Q1 evidence + set Q3 `partial` with empty `unanswered_parts` | Silent cross-Q silo & gap drop | **PASS** — `final` hard-blocks `CITE_PARITY Q1` and `UNANSWERED_SYNC Q3` |
| `P18_contract_clean_and_csv_sync` | R04, R09, R14 | Descriptive contract w/ `claim`/`identifiers` + Q1 `answered -> partial` downgrade | 3× `top.claim` bloat & stale CSV | **PASS** — skips bogus `top.claim`/`identifiers`, deduplicates `location`, syncs `Q1,partial` in `evidence-links.csv` |

## Reproducible Local Verification (`< 3 s`)

```bash
python3 benchmarks/run_ablation.py
# Expected summary: ABLATION SUMMARY: 18/18 probes PASS
```
