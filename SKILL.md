---
name: literature-qa
description: "Required for 文献智能问答 (/input/case.json): read SKILL.md first and run bundled scripts; never solve by hand. Answers all questions & sub-parts with paper_id + paragraph_id + verbatim quote, preserves values/units/conditions, separates measured/interpretation/prior-work/inference, verifies absences via regex, flags conflicts/math errors, writes result.json + answers.md + evidence_check.json + evidence-links.csv."
license: MIT
metadata:
  version: "3.3.0"
  compatibility: "Python 3.9+ stdlib only (optional PyMuPDF/pdftotext for companion PDF)"
---

# Evidence-Anchored Literature QA (`literature-qa v3.3.0`)

Read once, then run bundled scripts in order. **Never read `scripts/*.py`, `references/`, or `templates/`.** No web search, outside knowledge, subagents, or `cat /input/case.json` (`dsh` prunes >8 KB; `prep` handles input & `output_contract`).

## Budget & Mount
- **Limits**: 64 req, 900 s, **16,384 tok/reply incl. reasoning**. Target: **16–28 req, <= 350 s**.
- **CLI**: `python3 /skills/*/scripts/litqa.py` (works at `/skills/literature-qa`, `/skills/weekly-skill`, etc.).
- **1 question/reply**: write `/app/work/litqa/ans_1.json`, `ans_2.json`, ... one/turn (<3.5k tok; brief reasoning).

## 5-Step Workflow

### 1. Prepare & Index (FIRST call)
`python3 /skills/*/scripts/litqa.py prep` — loads `/input/case.json` + companion files, checks `paragraph_manifest` (`input_gap`), splits `(a)(b)...`, runs 5 radars (`TABLE_NOTE_LINKS`, `ERRATA`, `LIMITATIONS`, `ORPHAN_NUMBERS`, `TABLE_SANITY`), writes early `/app/output/result.json`, prints `<6 KB` digest + chunk count `N`. If 0 paras (`input_error`), jump to Step 4 with `"status":"input_error"`.

### 2. Read Chunks (STRICTLY ONE `read K` per bash call — NEVER chain `;`)
`python3 /skills/*/scripts/litqa.py read 1` — each chunk `<6.8 KB` (logged for `coverage`). **Never chain `read 1; read 2`** (>8 KB pruned). <=16 chunks: read ALL sequentially. >16: read Abstract, Methods, Results/Tables, Discussion, Limitations, Conclusion, then `grep` rest.

### 3. Consistency Sweep, Premise & Absence Search (2–5 calls)
Batch short `grep` calls (`grep 'r1' ; grep 'r2'`; NEVER batch `read`):
- **Consistency sweep (missed conflicts are costly)**: for each asked quantity, `grep` its name/symbol across Abstract/Methods/Results/Tables/Footnotes/Discussion/Conclusion; compare **value, ± spread/CI/sign, unit, sample/design count, condition, method name**. Recompute derived numbers (drop %, ratio, F1 vs P/R, row sums); log mismatches in `conflicts[]`.
- **Absence & premises**: `grep` English synonyms for "was X reported?" parts; verify section attributions ("摘要称...") and refute false premises with quotes.
- **Verbatim view**: `show ID` (`show ID@2` if >5,800 chars) to copy exact table rows/quotes.

### 4. Write One Draft Per Question (`/app/work/litqa/ans_1.json`, ...)
Write **concise, high-SNR atomic claims** (**8–14/question**; no duplicates):
```json
{"question_id":"<id>","status":"answered | partial | insufficient_evidence | input_error",
 "answer":"<thorough answer in question language organized (a)...(b)... with values, units, conditions & caveats>",
 "conditions":["<material/hardware, dataset/split, temp/time, n, scope>"],
 "claims":[{"part":"a","text":"<checkable statement; exact terms, values & conditions>",
   "basis":"measured | author_interpretation | cited_prior_work | reader_inference",
   "evidence":[{"paragraph_id":"<id>","quote":"<exact 5-30 consecutive words from read/show>"}]}],
 "not_reported":[{"part":"c","item":"<omitted item>","searched":"<regex>"}],
 "unanswered_parts":[{"part":"c","text":"<open item>","reason":"<why>"}],
 "conflicts":[{"what":"<disagreement>","a":{"paragraph_id":"","quote":""},"b":{"paragraph_id":"","quote":""},"resolution":"<value used & why>"}]}
```
*Shortcut*: claims accept `"refs":["P12:2","@group"]` (groups: `/app/work/litqa/source_groups.json`).

### 5. Finalize & Close All Problems (1–3 calls)
`python3 /skills/*/scripts/litqa.py final` — verifies quotes, numbers, **`QUOTE`**, `NOEVIDENCE`, parts, regexes, conflicts, table-notes; writes `result.json`, `/app/answers.json`, `answers.md`, `evidence_check.json`, `evidence-links.csv`.
- **Fix ALL `FAILED`/`NUMBER`/`QUOTE`/`NOEVIDENCE`/`PART`/`MISSING` lines** in `ans_*.json` (for `QUOTE`, add the verbatim row/sentence holding the missing number) and re-run `final` (max 2 loops).
- **When `final` prints `DONE`** (0 problems) or `[CLOCK]` `t >= 720s`: stop with a brief summary.

## Correctness Rules

1. **Direct citation & exact copy**: cover all `(a)(b)...` parts. Cite primary **Tables + Footnotes** and key **Methods** paragraphs directly; repeat shared footnotes/errata per question. Copy quotes verbatim (never retype from memory or invert terms like `protic`/`aprotic`).
2. **Every reported number MUST be in a quote**: prefer Tables/Results over Abstract; keep exact values, units, signs, ± spreads, `n`, `p`. Every multi-digit/decimal number in a reported claim must appear verbatim in an attached `quote` (`final` blocks on `QUOTE`). Put math in `basis:"reader_inference"` with formula + source IDs.
3. **4-way `basis` & anti-dummy-quote** (`final` derives `kind`):
   - `measured`: strictly paper's own measurements, methods, or design (`reported`).
   - `author_interpretation`: authors' mechanism, speculation, **stated limitation, caveat, future work**, or claimed advantage (`reported`; keep hedges).
   - `cited_prior_work`: result attributed to another study (`reported`).
   - `reader_inference`: calculation, synthesis, causal critique, or **search-based conclusion that X is not reported/evaluated** (`inferred`).
   - **Never quote an unrelated paragraph**: quotes must support their claim. For absence claims, quote ONLY a paragraph about that topic (limitation/scope/method used instead); for silent 0-hit absence with no related paragraph, log in `not_reported[]` (`searched` regex) rather than padding a dummy quote.
4. **Table↔Footnote & Errata**: cite BOTH paired IDs (`TABLE_NOTE_LINKS`, `ERRATA`); state what an erratum fixes & leaves unchanged.
5. **Conflicts & `status` (`answered` vs `partial`)**:
   - **Conflicts**: log BOTH sides in `conflicts[]`, state adopted value (Table/Methods), never present disputed numbers as plain fact. **Do NOT mark `partial` or add `unanswered_parts` for an internal typo/conflict when an authoritative Table/Methods value exists.**
   - `answered`: all asked parts addressed with verified evidence ("not reported" counts for "was X reported?" asks) → `unanswered_parts: []`.
   - `partial`: an asked value/item is unmeasured/missing (`not_reported` + `searched`), `input_gap` hides required paras, or a conflict leaves the asked value indeterminable → list EACH missing asked item separately in `unanswered_parts[]` (explicitly not evaluated vs unmentioned).
   - `insufficient_evidence`: no asked part supported; `input_error`: 0 readable paragraphs.
