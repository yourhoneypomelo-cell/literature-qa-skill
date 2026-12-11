---
name: literature-qa
description: "Required for 文献智能问答 (/input/case.json): read SKILL.md first and run bundled scripts; never solve by hand. Covers every question & sub-part with verbatim quotes, checks conflicts/footnotes/errata, separates measured/interpretation/prior-work/inference, verifies absences via regex, and emits clean multi-line result.json + answers.md."
license: MIT
metadata:
  version: "5.0.3"
  compatibility: "Python 3.9+ stdlib only (optional PyMuPDF/pdftotext for companion PDF)"
---

# Evidence-Anchored Literature QA (`literature-qa v5.0.3`)

Read once; run `python3 /skills/*/scripts/litqa.py` (`/skills/literature-qa`, `/skills/weekly-skill`, etc.). **Never read `scripts/*.py`, `references/`, `templates/`, or `cat /input/case.json`** (`dsh` prunes >8 KB). **Never write custom `parse.py`/`build.py`** or waste calls on `ls /input`, `cat task.md`/`scan.json`/`index.json`, or post-DONE `ls /app/output`. Offline; no subagents.

## Budget & Adaptive Pace
- **Limits**: 64 req, 900 s, **16,384 tok/reply incl. reasoning**. Follow `prep`'s `PACE`:
  - **Compact (`<= 4` chunks)**: **12–16 req**; **Long (`> 4` chunks)**: **16–24 req** (read chunks, 1–2 sweeps, **1 question/turn** + `final`).
- **16k crash guard**: NEVER emit parallel `ans_1`+`ans_2` tool calls in one assistant reply!
- **Accuracy > brevity**: never drop mechanisms, conditions, caveats, or table rows; verify direction, polarity, units, and footnote scope.

## 5-Step Workflow

### 1. Prepare & 5-Radar Scan (FIRST call)
`python3 /skills/*/scripts/litqa.py prep` — ingests `/input/case.json` + companions, checks manifest (`input_gap`), splits `(a)(b)...`, runs 5 radars (`TABLE_NOTE_LINKS`, `ERRATA`, `LIMITATIONS`, `ORPHAN_NUMBERS`, `TABLE_SANITY`), writes early `result.json`, prints digest (`TASK_MD`, radars, `CHUNKS`, `PACE`). If 0 paras (`input_error`), jump to Step 4.

### 2. Read Chunks (ONE `read K` per call — NEVER chain `;`)
`python3 /skills/*/scripts/litqa.py read 1`..`N` (`<7.4 KB`; logged; gated at `t>=420s` if 0 drafts). `<=16`: read ALL. `>16`: Abstract, Methods, Results/Tables, Discussion, Limitations, Conclusion, then `grep` rest.

### 3. Sweep, Inline Arithmetic & Absence Search (1–2 calls; batch with `;`)
- **Sweep & premise**: `grep` asked quantities across Abstract/Methods/Results/Tables/Footnotes/Discussion/Conclusion (`value, ±/CI/sign, unit, N, condition, method`); verify `prep` radars & section premises ("摘要称…", "结论称…") and refute false premises with quotes; `show ID` (`ID@2` if `>5.8k`) for exact tables.
- **Inline arithmetic**: check `%`, ratios, F1, unit conversions (`mg/μg/ng`, `1 mg=10⁶ ng`), or conflicts via inline `python3 -c '...'` inside sweep (no mental math, no extra turns); record formula in `reader_inference`.
- **Absence**: `grep` EN synonyms for every "was X reported/done?" ask.

### 4. Write 1 Question/Turn + `final` via Heredoc
Write **1 question per assistant turn** (`/app/work/litqa/ans_1.json`..`ans_3.json`, **NEVER parallel `ans_1`+`ans_2` calls**) + `final` in that call:
```bash
cat > /app/work/litqa/ans_1.json <<'EOF'
{"question_id":"<id>","status":"answered|partial|insufficient_evidence|input_error",
 "answer":"<complete answer in question language: (a)...(b)... values, units, comparators, conditions, mechanisms & caveats>",
 "conditions":["<material/hardware, dataset/split, temp/time, n, scope>"],
 "claims":[{"part":"a","text":"<atomic claim: values, conditions & attribution>",
   "basis":"measured|author_interpretation|cited_prior_work|reader_inference",
   "evidence":[{"paragraph_id":"<id>","quote":"<verbatim row/sentence with every reported number>"}]}],
 "not_reported":[{"part":"c","item":"<omitted>","searched":"<regex>"}],
 "unanswered_parts":[{"part":"c","text":"<open>","reason":"<why>"}],
 "conflicts":[{"what":"<diff>","a":{"paragraph_id":"","quote":""},"b":{"paragraph_id":"","quote":""},"resolution":"<adopted & why>"}]}
EOF
python3 /skills/*/scripts/litqa.py final
```
No claim cap (`"refs":["P12:2","@group"]`; no `TODO`/`TBD`). `final` aligns `cm^2`→`cm²`, expands `"a ... b"` into contiguous spans, and blocks `QUOTE` (w/ hint) if a reported number is absent from quotes.

### 5. Fix Once If Needed, Then STOP & Deliver Chinese Answer (0–1 calls)
- On `FIX ...`, edit `ans_k.json` or write `/app/work/litqa/patch_<qid>.json` (never clobber another patch) and re-run `final` (<=2 loops).
- **On `DONE`** (or `t>=720s`): **STOP** and deliver a **complete structured Chinese answer** (values/units/conditions, `[paragraph_id]`, `reported`/`inferred`, conflicts/gaps, `/app/output/` files).

## Correctness Rules (R01–R05)
1. **Coverage & no punting**: cover every `(a)(b)...`; write ALL key values, units, table ranges, comparators, exclusions, conditions, mechanisms & caveats directly in Chinese `answer` (**NEVER punt `"见 conditions/claims"`** or hide in English quotes). Repeat shared footnotes/errata/conditions per question.
2. **Numbers, direction & footnote scope**: prefer Tables/Results over Abstract; every reported number MUST be in an attached verbatim quote (never quote `--- | ---` or bare titles); preserve exact terms, polarities, units, `±`, `n`, `p`. Check EVERY cell inequality (`0.584 > 0.562`) before writing "all settings higher/lower"; for `IC50`/`IC10`/`EC50`/`LC50`/`error`/`loss`/`latency`/`time`, **lower = stronger/faster/better**. Apply table footnotes ONLY to columns/rows with their symbol (`*`, `†`, `a`, `3`).
3. **4-way `basis` & attribution** (`final` derives `kind`): `measured` (`reported`: paper's own data/methods/design); `author_interpretation` (`reported`: mechanism/speculation/limitation/advantage — mark `"作者认为/推测/归因于..."` & keep hedges); `cited_prior_work` (`reported`: prior study — mark `"作者引述前人研究..."`); `reader_inference` (`inferred`: calculation `"按原文计算..."`, synthesis, causal critique, or search-based absence — **NEVER leave `evidence: []`**; for absence claims attach a Methods/Limitations/scope quote showing what WAS measured/excluded + log 0-hit regex in `not_reported[]`).
4. **Footnotes, Errata, Conflicts & `status`**: cite BOTH paired IDs for `TABLE_NOTE_LINKS` & `ERRATA` (state what errata fix & leave unchanged). Log BOTH sides in `conflicts[]`, adopt Table/Methods value, and **keep `status:"answered"` + `unanswered_parts:[]` when Table/Methods resolves a conflict**. `answered`: all parts addressed ("not reported" counts for "was X reported?" asks). `partial`: ONLY when an asked item is unmeasured/missing (`not_reported`+`searched`) or `input_gap` hides paras — list **EACH** missing item separately in `unanswered_parts[]`.

## Exceptions
- `input_error` (0 paras) → `status:"input_error"`; `input_gap` → list affected parts in `unanswered_parts`. Unnumbered/`>5800` chars → printed IDs / `show ID@2`. `QUOTE`/`FAILED` → `ans_k.json` or `patch_<qid>.json` (<=2 loops). `t>=720s` → `final` once & stop.
