# Adversarial Ablation Benchmark (`benchmarks/run_ablation.py`)

> **Transparency Notice**: All 14 probes operate strictly on synthetic demonstration data (`examples/minimal/case.json`) and local controlled fault injections. They verify deterministic guardrail efficacy and are **not** official hidden Harbor cases or official contest scores.

## Purpose

Plain LLM literature QA routinely produces structurally valid JSON that still fails scientific accuracy, evidence grounding, or contract checks. `benchmarks/run_ablation.py` injects 14 high-frequency failure modes and verifies that `literature-qa v5.0.3` either **catches and reports** the exact defect or **deterministically heals** it without losing deliverables:

| Probe | Injected Fault | Expected Deterministic Behavior |
|---|---|---|
| `P01_dropped_question` | Delete `ans_3.json` | Emits `MISSING answer draft for Q3`, inserts honest `partial` placeholder, keeps Q1/Q2 intact |
| `P02_missing_subpart` | Drop part `(b)` claims from `Q1` | Emits `PART Q1(b)` and lowers `Q1` status from `answered` to `partial` |
| `P03_fabricated_quote` | Replace quote with fabricated text | Marks `verified="NOT_FOUND"`, emits `FAILED`, lowers `Q1` status to `partial` |
| `P04_partial_number_slice` | Slice `"50 uL"` from `"150 uL"` | Rejected by double-sided numeric boundary guard (`NOT_FOUND` + `FAILED`) |
| `P05_wrong_pid_autorepair` | Cite `P2` for a quote that lives in `P6` | Auto-relocates `paragraph_id` to `P6` (`verbatim_id_repaired`), logs repair |
| `P06_fuzzy_quote_snap` | Minor wording typo (`>= 0.86`) | Auto-snaps to exact verbatim source text (`repaired_to_source`), preserves numbers |
| `P07_reported_number_drift` | Mutate `12.4` → `19.7` in a `measured` claim | Emits `NUMBER Q1-C1: 19.7` while allowing Chinese structural indices (`表1`/`第2节`) with 0 FP |
| `P08_false_absence_claim` | Claim `"Na2SO4"` is `not_reported` | Re-runs regex across body, populates `search_hits`, emits `ABSENCE_HIT` advisory |
| `P09_table_f1_conflict_radar` | Inject P=0.80, R=0.70, F1=0.95 table row | `prep` flags `CHECK TABLE_SANITY` harmonic-mean inconsistency automatically |
| `P10_manifest_input_gap` | List missing `P99` in `paragraph_manifest` | `prep` flags `WARNING input_gap` and records gap in `coverage.material_warnings` & `uncertainties` |
| `P11_superscript_quote_norm` | Write `0.08 cm^2` / `10^-3` vs `0.08 cm²` / `10⁻³` | Index-mapped L2 matches verbatim and slices back exact original `0.08 cm²` / `10⁻³` |
| `P12_quote_num_guard_and_hint` | Omit `1000` from quote while `P2` contains it | Default `--strict` blocks with `QUOTE` + verbatim hint (`rc=1`); opt-in `--auto-quote` heals cleanly (`rc=0`) |
| `P13_line_safe_fuzzy_and_multiline_json` | Omit `[12]` citation in a typo quote vs bleed across a table newline | Structural-ref-aware fuzzy snap heals `[12]` omission cleanly while blocking adjacent-row bleed, and emits multi-line `result.json` |
| `P14_placeholder_and_monotonic_guard` | Corrupt `ans_2.json`, then inject `"TBD"` | Monotonic guard preserves prior clean `result.json`; recursive scanner blocks `PLACEHOLDER` |

## Run Locally

```bash
python3 benchmarks/run_ablation.py
```
