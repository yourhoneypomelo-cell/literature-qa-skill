---
name: literature-qa
description: "Required for 文献智能问答 (/input/case.json): read SKILL.md first and run bundled scripts; never solve by hand. Covers every question & sub-part with paper_id + paragraph_id + verbatim quote, checks conflicts/footnotes/errata, runs directional calc (R1..Rk), separates measured/interpretation/prior-work/inference, verifies absences via regex, emits result.json + answers.md + evidence_check.json + evidence-links.csv."
license: MIT
metadata:
  version: "4.2.0"
  compatibility: "Python 3.9+ stdlib only (optional PyMuPDF/pdftotext for companion PDF)"
---

# Evidence-Anchored Literature QA (`literature-qa v4.2.0`)

Read once, then run `python3 /skills/*/scripts/litqa.py` in order (`/skills/literature-qa`, `/skills/weekly-skill`, etc.). **Never read `scripts/*.py`, `references/`, `templates/`, or `cat /input/case.json`** (`dsh` prunes >8 KB). **Never write custom `parse.py`/`build.py`** or waste calls on `ls /input`, `cat task.md`, `cat scan.json`, `index.json`, or post-DONE `ls /app/output` (`prep` & `final` print all needed info). No web search, outside knowledge, or subagents.

## Budget & Accuracy Priority
- **Limits**: 64 req, 900 s, **16,384 tok/reply incl. reasoning**. Target: **16–30 req, <= 550 s** (**1 question/reply** so reasoning stays thorough below 16k).
- **Accuracy beats brevity**: never drop mechanisms, conditions, caveats, or table rows; verify every comparison direction, polarity, unit, and footnote scope.

## 5-Step Workflow

### 1. Prepare & 9-Radar Scan (FIRST call — start here)
`python3 /skills/*/scripts/litqa.py prep` — ingests `/input/case.json` + companions, checks manifest (`input_gap`), splits `(a)(b)...`, runs 9 conflict/table/stat/errata/limitation radars (`scan.json`), writes early `result.json`, prints `<6.5 KB` digest (`TASK_MD`, radar alerts, `CHUNKS (N)`). On `input_error` (0 paras), jump to Step 4 (`"status":"input_error"`).

### 2. Read Chunks (STRICTLY ONE `read K` per call — NEVER chain `;`)
`python3 /skills/*/scripts/litqa.py read 1` ... `N` (`<7.4 KB`; logged for `coverage`; gated at `t>=420s` if 0 drafts). `<=16` chunks: read ALL. `>16`: read Abstract, Methods, Results/Tables, Discussion, Limitations, Conclusion, then `grep` rest.

### 3. Sweep, Focused `calc` & Absence Search (1–4 calls; batch short cmds with `;`)
- **Consistency sweep & premise check**: `grep` asked quantities across Abstract/Methods/Results/Tables/Footnotes/Discussion/Conclusion (`value, ±/CI/sign, unit, N, condition, method, light source`); verify `prep` radars; verify premises ("摘要称…", "结论称…") and refute false premises with quotes; `show ID` (`ID@2` if `>5.8k` chars) for exact tables/quotes.
- **Focused `calc` (3–10 high-value checks — skip trivial subtractions)**: verify paper-claimed derived metrics, key `%`/ratios/F1/stats, conflict arithmetic, or direction checks:
  - `litqa.py calc --op pct_change --base 21.3 --new 24.1 --label "PCE gain" --reported "13.1%" --source "P18,P22"`
  - `litqa.py calc --op compare 0.584 0.562 --label "ColdDrug AUPRC" --source "P45"` (add `--lower-is-better` for `IC50`/`IC10`/`EC50`/`LC50`/`error`/`loss`/`latency`/`time`). Also: `kn_pct`, `ratio`, `diff`, `f1`, `sum`, `mean`, `ci95`, `t2`, `chi2_2x2`, `--expr`. Cite ONLY verified final `"recompute":["R1"]` (`final` exports cited `R#` only).
- **Absence**: `grep` EN synonyms for every "was X reported/done?" ask before concluding absence.

### 4. Write 1 Question Directly + `final` in ONE Bash Call (3 calls)
Write `/app/work/litqa/ans_1.json` via heredoc **and run `final` in the same call**, then `ans_2.json`, `ans_3.json`:
```bash
cat > /app/work/litqa/ans_1.json <<'EOF'
{"question_id":"<id>","status":"answered | partial | insufficient_evidence | input_error",
 "answer":"<thorough answer in question language: (a)...(b)... with values, units, comparators, conditions, mechanisms & caveats>",
 "conditions":["<material/hardware, dataset/split, temp/time, n, scope>"],
 "claims":[{"part":"a","text":"<atomic claim with values, conditions & attribution>",
   "basis":"measured | author_interpretation | cited_prior_work | reader_inference",
   "recompute":["R1"],
   "evidence":[{"paragraph_id":"<id>","quote":"<verbatim row/sentence holding every reported number>"}]}],
 "not_reported":[{"part":"c","item":"<omitted item>","searched":"<regex>"}],
 "unanswered_parts":[{"part":"c","text":"<open item>","reason":"<why>"}],
 "conflicts":[{"what":"<disagreement>","a":{"paragraph_id":"","quote":""},"b":{"paragraph_id":"","quote":""},"resolution":"<value used & why>"}]}
EOF
python3 /skills/*/scripts/litqa.py final
```
No claim cap (omit `"recompute"` unless citing `R#`; shortcut `"refs":["P12:2","@group"]`; no `TODO`/`TBD`). `final` aligns `cm^2`→`cm²`, splits `"frag1 ... frag2"` into contiguous spans, and blocks on `QUOTE` (with hint) if a reported number is absent from quotes.

### 5. Fix Once If Needed, Then STOP & Deliver Complete Chinese Answer (0–1 calls)
- On `FIX ...` (`FAILED`/`NUMBER`/`QUOTE`/`NOEVIDENCE`/`PART`/`PLACEHOLDER`), edit `ans_k.json` or write per-question `/app/work/litqa/patch_<qid>.json` (e.g. `patch_Q2.json`, never overwriting another question's patch) and re-run `final` (max 2 loops).
- **On `DONE`** (or `t>=720s`): **STOP immediately** and deliver a **complete structured Chinese answer** (conclusions, values/units/conditions, `[paragraph_id]`, `reported`/`inferred`, conflicts/gaps, `/app/output/` files).

## Correctness Rules (R01–R05)
1. **Coverage & no passive-in-quote**: cover every `(a)(b)...`; state every key value, unit, comparator, distractor exclusion, condition, mechanism, and scope limit explicitly in Chinese `answer`/`conditions`/`claims[].text` (never rely on English quotes alone). Repeat shared footnotes/errata/conditions per question.
2. **Numbers, direction & footnote scope**: prefer Tables/Results over Abstract; every reported number MUST be in an attached verbatim quote (never quote `--- | ---` or bare titles); preserve exact terms, polarities, units, `±`, `n`, `p`. Check EVERY cell inequality (`0.584 > 0.562`) before writing "all settings higher/lower"; for `IC50`/`IC10`/`EC50`/`LC50`/`error`/`loss`/`latency`/`time`, **lower = stronger/faster/better**. Apply table footnotes ONLY to columns/rows carrying their symbol (`*`, `†`, `a`, `3`).
3. **4-way `basis` & attribution** (`final` derives `kind`): `measured` (`reported`: paper's own data/methods/design); `author_interpretation` (`reported`: mechanism/speculation/limitation/advantage — mark `"作者认为/推测/归因于..."` & keep hedges); `cited_prior_work` (`reported`: prior study — mark `"作者引述前人研究..."`); `reader_inference` (`inferred`: calculation `"按原文计算..."` + `"recompute"`, synthesis, causal critique, or search-based absence; never attach dummy quotes; 0-hit → `not_reported[]` + `searched`).
4. **Footnotes, Errata, Conflicts & `status`**: cite BOTH paired IDs for `TABLE_NOTE_LINKS` & `ERRATA` (state what errata fix & leave unchanged). Log BOTH sides in `conflicts[]`, adopt Table/Methods value, and **keep `status:"answered"` + `unanswered_parts:[]` when Table/Methods resolves a conflict**. `answered`: all parts addressed ("not reported" counts for "was X reported?" asks). `partial`: ONLY when an asked item is unmeasured/missing (`not_reported`+`searched`) or `input_gap` hides paras — list **EACH** missing item separately in `unanswered_parts[]`.

## Exceptions
- `input_error` (0 paras) → `status:"input_error"`; `input_gap` → list affected parts in `unanswered_parts`. Unnumbered/`>5800` chars → printed IDs / `show ID@2`. `QUOTE`/`FAILED` → `ans_k.json` or `patch_<qid>.json` (<=2 loops). `t>=720s` → `final` once & stop.
