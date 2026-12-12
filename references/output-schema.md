# Input & Output Schema Reference (`literature-qa v5.1.2`)

## 1. Supported Inputs (`/input/`)

- **Primary file**: `/input/case.json` (or any JSON containing `case_id`/`questions` under `/input/`).
  - Preserves exact types for `case_id`, `paper_id`, and `material_version` (supporting strings and integers; also resolves `case_input_version`, `source.paper_id`, `paper.paper_id`, `task_instruction`/`instruction`, and companion metadata).
  - Supports inline numbered paragraphs (`paragraphs`, `sections`, `abstract`, `tables`, `figures`, `captions`, `footnotes`, `errata`, `references`, dict-of-id→text, and `rows`/`cells` 2D tables).
  - Validates `paragraph_manifest` / `paragraph_ids` lists against loaded paragraphs and emits `input_gap` warnings when listed IDs are missing.
- **Companion / referenced files under `/input/`**: Automatically loads referenced or sibling `.json`, `.jsonl`, `.md`, `.txt`, `.csv`, `.tsv`, `.xml`, `.html`, `.tex`, `.docx`, and `.pdf` (silent PyMuPDF or `pdftotext` fallback) while skipping `task.md`, `resources.yaml`, and benchmark anchor files. Unreadable/empty/binary files are quarantined and logged in `warnings` and `uncertainties`.

## 2. Five Atomic Deliverables Written by `litqa.py final`

| Path | Role |
|---|---|
| `/app/output/result.json` | Primary structured deliverable (clean multi-line `indent=1` JSON; dynamically adapted to any declared `output_contract`, including status `enum` and `additionalProperties: false`, without cloning descriptive singular aliases). |
| `/app/answers.json` | Legacy contract mirror synchronized automatically alongside `result.json`. |
| `/app/output/answers.md` | Human- and evaluator-readable Markdown report with Q&A, `status_note`, conditions, indented verbatim quotes, full dual-side conflict quotes (`Side A` & `Side B`), read/partially-read/unread coverage with reasons, keyword searches, material warnings, `sha256_16` provenance, and verification metrics table. |
| `/app/output/evidence_check.json` | Self-identifying machine-readable verification ledger (`skill`, `version`, `case_id`, `paper_id`, `status`, `per_question_status`, `paragraphs_read`, `elapsed_s`, `stats`, `problems`, `advisories`, `repairs`, `contract_errors`). |
| `/app/output/evidence-links.csv` | Flat **12-column** claim-to-quote traceability matrix (`question_id`, `status` [post-reconciliation], `claim_id`, `part`, `kind`, `basis`, `claim_text`, `paper_id`, `paragraph_id`, `quote`, `verified`, `match_level`). Conflict quote pairs reside in `result.json` and `answers.md`. |

Independent verification of any existing output directory is run via `python3 /skills/*/scripts/litqa.py check --work <work> --out <out>` (no stray `.py` scripts are written into `/app/output/`).

## 3. Core `result.json` Field Dictionary

- **Identifiers**: `case_id`, `paper_id`, `material_version`, `status` (`answered | partial | insufficient_evidence | input_error`, adapted if `output_contract` declares a custom status enum).
- **`answers[]`**: One item per input question in exact input order:
  - `question_id`, `question`, `status`, optional `status_note`, `answer`, `conditions[]`
  - `claims[]`: `{claim_id, part, text, kind ("reported"|"inferred"), basis ("measured"|"author_interpretation"|"cited_prior_work"|"reader_inference"), evidence: [{paper_id, paragraph_id, quote, section, verified, match_level}], untraced_numbers?}`
  - `not_reported[]`: `{part, item, searched, search_hits[]}` (regex re-executed deterministically by `final`)
  - `unanswered_parts[]`: `{part, text, reason, searched?, search_hits?}`
  - `conflicts[]`: `{what, a: {paper_id, paragraph_id, quote, verified, match_level, section}, b: {paper_id, paragraph_id, quote, verified, match_level, section}, resolution}`
- **`coverage`**: Tamper-proof reading record built strictly from actual `litqa.py read`/`show`/`grep` calls (`read_sections`, `partially_read_sections`, `unread_sections`, `paragraphs_read`, `keyword_searches`, `method`, `material_warnings`).
- **Audit & Contract Views**: `result` (compact `{answers: [{question_id, status, answer}]}` view), `claims[]` (flattened across questions with `source_id`, deduplicated `location[]`, and full verbatim `evidence[]`), `uncertainties[]` (unified open parts, not-reported items, conflicts, material warnings), `verification{}`, `provenance{}` (`skill`, `material_files`, `material_hashes`, `source_title`, `doi`, `note`), and `artifacts[]`.

## 4. Draft Patching (`patch_<qid>.json`) & Reusable Source Groups (`@group`)

- **`/app/work/litqa/patch_<qid>.json`**: Non-destructive per-question overrides applied in sorted filename order. Supported keys: `question_id`, `status`, `answer`, `conditions`, `add_conditions`, `claims`, `replace_claims` (`{"Q1-C1": {"evidence": [...]}}`), `add_claims`, `delete_claims`, `not_reported`, `add_not_reported`, `unanswered_parts`, `add_unanswered_parts`, `conflicts`, `add_conflicts`. Unsupported keys or unmatched `replace_claims` IDs emit explicit `DRAFT` errors.
- **`/app/work/litqa/source_groups.json`**: Map of group name → list of `{paragraph_id, quote}` or `"P5:1"` sentence refs, expanded whenever a claim includes `"refs": ["@group_name"]`.
