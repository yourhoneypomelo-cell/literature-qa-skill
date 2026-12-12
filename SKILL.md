---
name: literature-qa
description: "Required for 文献智能问答 (/input/case.json): read SKILL.md first and run bundled scripts; never solve by hand. Covers every question & sub-part with verbatim quotes, checks conflicts/footnotes/errata/polarity/math/absences, separates 4-tier attribution, and emits multi-line /app/output/result.json + answers.md."
license: MIT
metadata:
  version: "5.1.2"
  compatibility: "Python 3.9+ stdlib only (optional PyMuPDF/pdftotext for companion PDF)"
---

# Evidence-Anchored Literature QA (`literature-qa v5.1.2`)

Read once; run `python3 /skills/*/scripts/litqa.py` (`/skills/literature-qa`, `/skills/weekly-skill`, etc.). **Never read `scripts/*.py`, `references/`, `templates/`, or `cat /input/case.json`** (`dsh` prunes >8 KB). **Never write custom `parse.py`/`build.py`** or run `ls /input`, `cat task.md`/`scan.json`/`index.json`, or post-DONE `ls /app/output`. Offline; no subagents.

## Budget & Adaptive Pace
- **Limits**: 64 req, 900 s, **16,384 tok/reply incl. reasoning**. Follow `prep`'s `PACE`: **Compact (`<=4` chunks)**: 12–16 req; **Long (`>4` chunks)**: 16–24 req (1 Q/turn + `final`).
- **16k guard**: NEVER emit parallel `ans_1`+`ans_2` calls in one reply!
- **Accuracy > brevity**: never rush or drop mechanisms, controls, negative findings, conditions, caveats, or table rows; verify direction, polarity, units & footnote scope.

## 5-Step Workflow

### 1. Prepare & Radar Scan (FIRST call)
`python3 /skills/*/scripts/litqa.py prep` — ingests `/input/case.json` + companions, checks manifest (`input_gap`), splits `(a)(b)...`, runs 5 core + 3 silent-when-clean radars (`TABLE_NOTE_LINKS`, `ERRATA`, `LIMITATIONS`, `ORPHAN_NUMBERS`, `TABLE_SANITY`, `NEG_CONTROL/OMISSION_RATIONALE`, `STAT_GROUPS/UNIT_SCALES`, `BOUNDS_AND_DF`), writes early `/app/output/result.json`, prints `CASE_INSTRUCTION`, `TASK_MD`, radars, `CHUNKS`, `PACE`. If 0 paras (`input_error`), jump to Step 4.

### 2. Read Chunks (ONE `read K` per call — NEVER chain `;`)
`python3 /skills/*/scripts/litqa.py read 1`..`N` (`<=7.4 KB`; logged; gated at `t>=420s` if 0 drafts). `<=16`: read ALL once. `>16`: Abstract, Methods, Results/Tables, Discussion, Limitations, Conclusion, then `grep` rest.

### 3. Sweep, Inline Arithmetic & Absence Search (1–2 calls; batch with `;`)
- **Sweep & premise**: `grep` (`-i`/`-E`/`-F`) asked quantities (`value, ±/CI/sign, unit, N, condition, method`); verify `prep` radars & section premises ("摘要称…") and refute false premises with quotes; `show ID` (`ID@2` if `>5.8k`) for exact tables.
- **Inline arithmetic**: check `%`, 2-decimal ratios, diffs, F1, unit scales (`1 mg=10⁶ ng`), or conflicts via `python3 -c '...'` inside sweep (no mental math); log formula in `reader_inference`.
- **Absence**: `grep` EN synonyms for every "was X reported/done?" ask.

### 4. Write 1 Question/Turn + `final` Immediately
Write **1 question/turn** (`/app/work/litqa/ans_1.json`..`ans_3.json`, **NEVER parallel `ans_1`+`ans_2`**) and run `final` right away:
```bash
cat > /app/work/litqa/ans_1.json <<'EOF'
{"question_id":"<id>","status":"answered|partial|insufficient_evidence|input_error",
 "answer":"<complete CN/question-lang answer: (a)...(b)... values, units, comparators, conditions, mechanisms & caveats>",
 "conditions":["<material/hardware, dataset/split, temp/time, n, scope>"],
 "claims":[{"part":"a","text":"<atomic claim: values, conditions & attribution>",
   "basis":"measured|author_interpretation|cited_prior_work|reader_inference",
   "evidence":[{"paragraph_id":"<id>","quote":"<concise verbatim row/sentence covering EVERY reported number>"}]}],
 "not_reported":[{"part":"c","item":"<omitted>","searched":"<regex>"}],
 "unanswered_parts":[{"part":"c","text":"<open>","reason":"<why>"}],
 "conflicts":[{"what":"<diff>","a":{"paragraph_id":"","quote":""},"b":{"paragraph_id":"","quote":""},"resolution":"<adopted & why>"}]}
EOF
python3 /skills/*/scripts/litqa.py final
```
No claim cap (`"refs":["P12:2","@group"]`; no `TODO`/`TBD`). `final` aligns `cm^2`→`cm²`, expands `"a ... b"` into contiguous spans, and blocks `QUOTE`/`POLARITY`/`MATH`/`CITE_PARITY`/`UNANSWERED_SYNC`/`NOEVIDENCE`.

### 5. Fix Once If Needed, Then STOP & Deliver Chinese Answer (0–1 calls)
- On `FIX ...`, edit `ans_k.json` or write `/app/work/litqa/patch_<qid>.json` and re-run `final` (<=2 loops).
- **On `DONE`** (or `t>=720s`): **STOP IMMEDIATELY** (never edit or re-run `final` after `DONE`) — `/app/output/result.json` (+ `/app/answers.json`, `answers.md`, `evidence_check.json`, `evidence-links.csv`) is ready. Write a **complete structured Chinese answer** (values/units/conditions, `[paragraph_id]`, `reported`/`inferred`, conflicts/gaps).

## Correctness Rules (R01–R05)
1. **Coverage, self-containment & no punting**: cover every `(a)(b)...`; write ALL key values, units, table rows, **all** pairwise stat-group letters (`a/b/ab`), comparators, negative/undetected controls, conditions, mechanisms, caveats & **omission rationales** in Chinese `answer` (**NEVER punt `"见 conditions/claims"`**). Cite every equation, condition, footnote & `P#` in *that* Q's `claims[].evidence[]`.
2. **Numbers, direction & footnote scope**: prefer Tables/Results over Abstract; every reported number MUST be in an attached concise verbatim quote (never dump whole paragraphs or `--- | ---`); preserve exact EN qualifiers, polarities, units, `±`, `n`, `p`. Check EVERY row/cell inequality (`0.584 > 0.562`) before `均/唯一/all higher/lower`; for `IC50`/`IC10`/`EC50`/`LC50`/`error`/`loss`/`latency`/`time`, **lower = stronger/faster/better**. Scope footnotes strictly to marked symbols (`*`, `†`, `a`, `3`).
3. **4-way `basis`** (`final` derives `kind`): `measured` (`reported`: paper's own data/methods/design); `author_interpretation` (`reported`: `"作者认为/推测/归因于..."` + hedges); `cited_prior_work` (`reported`: `"作者引述前人研究..."`); `reader_inference` (`inferred`: `"按原文计算..."`, synthesis, critique, or search-based absence — **NEVER `evidence: []`**; on absence quote ONLY a relevant Methods/Limitations/scope para, never an unrelated para, + log regex in `not_reported[]`).
4. **Conflicts & 4 statuses**: different quantities/groups/conditions are **NOT** a conflict. On genuine clashes, check dual readings ("reduced *by*" vs "*to*"), log BOTH quotes in `conflicts[]`, adopt Table/Methods, and **keep `status:"answered"` + `unanswered_parts:[]`**. `answered`: all parts addressed ("not reported" answers "was X reported?"). `partial`: asked data missing (`not_reported`+`searched`) or `input_gap` — list **EACH** gap separately in `unanswered_parts[]`. `insufficient_evidence`: all parts unaddressed. `input_error`: 0 paras.

## Exceptions
- `input_error`→`status:"input_error"`; `input_gap`→`unanswered_parts`; unnumbered/`>5800` chars→printed IDs / `show ID@2`; `FIX`→`ans_k.json`/`patch_<qid>.json` (<=2 loops); `t>=720s`→`final` once & stop.
