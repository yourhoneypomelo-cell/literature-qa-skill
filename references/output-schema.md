# Input & Output Schema Reference (`literature-qa v3.0.0`)

## 1. Supported Inputs (`/input/`)

- **Primary file**: `/input/case.json` (or any JSON containing `case_id`/`questions` under `/input/`).
  - Preserves exact types for `case_id`, `paper_id`, and `material_version` (also resolves `case_input_version`, `source.paper_id`, `paper.paper_id`, and companion metadata).
  - Supports inline numbered paragraphs (`paragraphs`, `sections`, `abstract`, `tables`, `figures`, `captions`, `footnotes`, `errata`, `references`, dict-of-id→text, and `rows`/`cells` 2D tables).
  - Validates `paragraph_manifest` / `paragraph_ids` lists against loaded paragraphs and emits `input_gap` warnings when listed IDs are missing.
- **Companion / referenced files under `/input/`**: Automatically loads referenced or sibling `.json`, `.jsonl`, `.md`, `.txt`, `.csv`, `.tsv`, `.xml`, `.html`, `.tex`, `.docx`, and `.pdf` (silent PyMuPDF or `pdftotext` fallback) while skipping `task.md`, `resources.yaml`, and benchmark anchor files. Unreadable/empty/binary files are quarantined and logged in `warnings` and `uncertainties`.

## 2. Deliverables Written by `litqa.py final`

| Path | Role |
|---|---|
| `/app/output/result.json` | Primary structured deliverable (dynamically adapted to any declared `output_contract`, including status `enum` and `additionalProperties: false`). |
| `/app/answers.json` | Legacy contract mirror synchronized automatically alongside `result.json`. |
| `/app/output/answers.md` | Human- and evaluator-readable Markdown report with Q&A, conditions, claims, quotes, conflicts, coverage, and verification metrics. |
| `/app/output/evidence_check.json` | Machine-readable verification ledger (`stats`, `problems`, `advisories`, `repairs`, `contract_errors`, `elapsed_s`). |
| `/app/output/evidence-links.csv` | Flat tabular claim-to-quote traceability matrix (`question_id`, `claim_id`, `part`, `kind`, `basis`, `paper_id`, `paragraph_id`, `quote`, `verified`, `match_level`). |
| `/app/output/verify_qa.py` | Standalone zero-dependency verifier CLI (`python3 /app/output/verify_qa.py`) that independently validates `result.json`. |

## 3. Core `result.json` Field Dictionary

- **Identifiers**: `case_id`, `paper_id`, `material_version`, `status` (`answered | partial | insufficient_evidence | input_error`, adapted if `output_contract` declares a custom status enum).
- **`answers[]`**: One item per input question in exact input order:
  - `question_id`, `question`, `status`, `answer`, `conditions[]`
  - `claims[]`: `{claim_id, part, text, kind ("reported"|"inferred"), basis ("measured"|"author_interpretation"|"cited_prior_work"|"reader_inference"), evidence: [{paper_id, paragraph_id, quote, section, verified, match_level}]}`
  - `not_reported[]`: `{part, item, searched, search_hits[]}` (regex re-executed deterministically by `final`)
  - `unanswered_parts[]`: `{part, text, reason, searched?, search_hits?}`
  - `conflicts[]`: `{what, a: {paper_id, paragraph_id, quote, verified}, b: {paper_id, paragraph_id, quote, verified}, resolution}`
- **`coverage`**: Tamper-proof reading record built strictly from actual `litqa.py read`/`show`/`grep` calls (`read_sections`, `partially_read_sections`, `unread_sections`, `paragraphs_read`, `keyword_searches`, `method`, `material_warnings`).
- **Audit & Contract Views**: `result` (compact answer summary), `claims[]` (flattened across questions with `source_id` and `location[]`), `uncertainties[]` (unified open parts, not-reported items, conflicts, material warnings), `verification{}` (counts of verbatim/repaired/unverified quotes, checked/untraced numbers, absence checks, open problems), `provenance{}`, and `artifacts[]`.
