---
name: literature-qa
description: "Required for every 文献智能问答 case (/input/case.json): read this SKILL.md first and execute its bundled scripts in order; do not solve by hand. Evidence-anchored scientific paper QA: answers every question and sub-question (a)(b)(c) using only supplied paragraphs with paper_id + paragraph_id + verbatim quote per claim, preserves values/units/conditions, separates measured facts, author interpretation, cited prior work and reader inference, verifies not-reported items via logged regex search, flags conflicts & arithmetic inconsistencies, and delivers result.json (+ /app/answers.json, answers.md, evidence_check.json, evidence-links.csv, verify_qa.py)."
license: MIT
metadata:
  version: "3.1.0"
  compatibility: "Python 3.9+ stdlib only (optional PyMuPDF/pdftotext for companion PDF)"
---

# Evidence-Anchored Literature QA (`literature-qa v3.1.0`)

Read once, then run the bundled script in order. **Never read `scripts/*.py`, `references/`, or `templates/` during a case run.** Never use web search, outside knowledge, subagents, or `cat` on `/input/case.json` or `/input/task.md` (`dsh` prunes >8 KB; `prep` already parses inputs & `output_contract`).

## Budget & Mount

- **Limits**: 64 req, 900 s, **16,384 tok/reply incl. reasoning**. Target: **10–18 req, <= 200 s**.
- **CLI**: `python3 /skills/*/scripts/litqa.py` (works under `/skills/literature-qa`, `/skills/weekly-skill`, etc.).
- **One question per reply**: write `/app/work/litqa/ans_1.json`, `ans_2.json`, ... strictly one file per turn (<3k tok each; brief reasoning).

## 5-Step Workflow

### 1. Prepare & Index (FIRST bash call — skip `ls`/`cat`)
```bash
python3 /skills/*/scripts/litqa.py prep
```
Ingests `/input/case.json` + companion files, checks `paragraph_manifest` (`input_gap`), splits questions into `(a)(b)...`, runs 5 radars (`TABLE_NOTE_LINKS`, `ERRATA`, `LIMITATIONS`, `ORPHAN_NUMBERS`, `TABLE_SANITY`), writes early skeleton `/app/output/result.json`, and prints a `<6 KB` digest with chunk count `N`. If 0 paragraphs (`input_error`), jump to Step 4 with `"status": "input_error"`.

### 2. Read Body Chunks (STRICTLY ONE `read K` per bash call — NEVER chain `;`)
```bash
python3 /skills/*/scripts/litqa.py read 1
```
Each chunk is `<6.8 KB` (logged for `coverage`). **Never chain `read 1; read 2`** (combined >8 KB gets pruned). Up to 16 chunks: read ALL one by one. Over 16: read Abstract, Methods, Results/Tables, Discussion, Limitations, Conclusion, then `grep` rest.

### 3. Combined Sweep, Premise & Absence Search (1–2 bash calls)
Batch short `grep` calls (`grep 'r1' ; grep 'r2'`; NEVER batch `read`):
- **Absence**: grep English synonyms for every "does the paper report / was X measured" sub-part.
- **Conflicts & arithmetic**: verify every `ORPHAN_NUMBERS` / `TABLE_SANITY` alert and recompute stated derived values (drop %, ratio, F1 vs P & R). Real mismatches go in `conflicts[]`.
- **Premises**: if a question attributes a claim to a section ("摘要中称..."), verify that section; if false, refute with verbatim quote.
- **Full/sentence view**: `show ID` (`show ID@2` if >5,800 chars; `--sents` for `ID:1` refs).

### 4. Write One Draft Per Question (`/app/work/litqa/ans_1.json`, ...)
Write **4–7 focused, high-density claims per question** (combine facts from the same condition/row; do NOT split into 12–16 micro-claims):
```json
{
  "question_id": "<exact id from prep>",
  "status": "answered | partial | insufficient_evidence | input_error",
  "answer": "<clear answer in question language organized (a)... (b)... with exact values, units, comparators, conditions & exclusions>",
  "conditions": ["<material/hardware, dataset/split, temp/time, n, scope>"],
  "claims": [{
    "part": "a",
    "text": "<checkable statement in question language; state key values/conditions explicitly>",
    "basis": "measured | author_interpretation | cited_prior_work | reader_inference",
    "evidence": [{"paragraph_id": "<id>", "quote": "<verbatim 5-30 words from paragraph>"}]
  }],
  "not_reported": [{"part": "c", "item": "<omitted item>", "searched": "<regex>"}],
  "unanswered_parts": [{"part": "c", "text": "<open item>", "reason": "<why>"}],
  "conflicts": [{"what": "<disagreement>", "a": {"paragraph_id": "", "quote": ""}, "b": {"paragraph_id": "", "quote": ""}, "resolution": "<value used & why>"}]
}
```
*Shortcut*: claims also accept `"refs":["P12:2","@group"]` (groups in `/app/work/litqa/source_groups.json`).

### 5. Finalize & Stop (1 call, max 2 fix loops)
```bash
python3 /skills/*/scripts/litqa.py final
```
Auto-repairs minor ID/quote drift, verifies numbers/parts/regexes/conflicts/table-notes, adapts `output_contract`, and writes `/app/output/result.json`, `/app/answers.json`, `answers.md`, `evidence_check.json`, `evidence-links.csv`, `verify_qa.py`.
- On `FAILED`/`NUMBER`/`PART`/`MISSING`: fix ONLY affected `ans_*.json` and re-run `final` (max 2 loops).
- **When `final` prints `DONE`** (or `[CLOCK]` `t >= 720s`): **STOP IMMEDIATELY**—do NOT run `verify_qa.py`, `head`, or extra checks; return a brief summary.

## Correctness Rules

1. **Full coverage & self-containment**: cover every `(a)(b)...` part. Put all key numbers, units, signs, ± spreads, `n`, `p`, conditions, and exclusions in `answer`/`claims[].text` (never rely on quotes alone). Repeat shared footnotes/errata in every question using them.
2. **Numbers & math**: prefer Tables/Results over Abstract. Never compute inside `measured`; put calculations/comparisons in a separate `basis: "reader_inference"` claim showing the formula.
3. **4-way `basis`** (`final` derives `kind` = `reported` / `inferred`):
   - `measured`: paper's own measurements/methods/design (`reported`).
   - `author_interpretation`: authors' mechanism/speculation/claimed advantage (`reported`; write "作者认为/推测...", keep hedges).
   - `cited_prior_work`: prior-study result cited by authors (`reported`; write "作者引述前人研究...").
   - `reader_inference`: your calculation, synthesis, causal critique, or absence conclusion (`inferred`).
4. **Table↔Footnote & Errata**: cite BOTH paired paragraphs (`TABLE_NOTE_LINKS`, `ERRATA`) and state what the erratum fixes and leaves unchanged.
5. **Status (`answered` vs `partial`)**:
   - `answered`: ALL asked parts conclusively answered with no missing asked data and no unresolved conflict → `unanswered_parts: []` (NEVER invent unasked gaps!).
   - `partial`: any asked part is unmeasured/missing (`not_reported` + `searched` regex, or `input_gap`), OR an unresolved discrepancy prevents a single definitive value → list exact gap/conflict in `unanswered_parts` and record both sides in `conflicts[]`.
   - `insufficient_evidence`: no asked part is supported by the text.

## Exceptions
- **0 paras / corrupt**: `status: "input_error"`; never invent. **Missing manifest IDs**: log in `unanswered_parts`.
- **Synthesized IDs**: cite verbatim. **Clock `t >= 720s`**: run `final` once and stop.
