---
name: literature-qa
description: "Required for 文献智能问答 (/input/case.json): read SKILL.md first and run bundled scripts; never solve by hand. Answers all questions & sub-parts with paper_id + paragraph_id + verbatim quote, logs calc recomputations (R1..Rk), separates measured/interpretation/prior-work/inference, verifies absences via regex, flags conflicts/stat errors, emits result.json + answers.md + evidence_check.json + evidence-links.csv."
license: MIT
metadata:
  version: "4.1.0"
  compatibility: "Python 3.9+ stdlib only (optional PyMuPDF/pdftotext for companion PDF)"
---

# Evidence-Anchored Literature QA (`literature-qa v4.1.0`)

Read once, then run scripts in order. **Never read `scripts/*.py`, `references/`, `templates/`, or `cat /input/case.json`** (`dsh` prunes >8 KB on all tools; `prep` handles input & contract). No web search, outside knowledge, or subagents.

## Budget & Precision
- **Limits**: 64 req, 900 s, **16,384 tok/reply incl. reasoning**. Target: **14–22 req, <= 220 s**.
- **Concise & exact**: brief reasoning (**1 question/reply, <3.5k tok**), ALWAYS verify signs, term polarity (`protic`/`aprotic`), and exact Table values.
- **CLI**: `python3 /skills/*/scripts/litqa.py` (`/skills/literature-qa`, `/skills/weekly-skill`, etc.).

## 5-Step Workflow

### 1. Prepare & 9-Radar Scan (FIRST call)
`python3 /skills/*/scripts/litqa.py prep` — ingests `/input/case.json` + companions, checks manifest (`input_gap`), splits `(a)(b)...`, runs **9 radars** (`TABLE_NOTE_LINKS`, `ERRATA`, `LIMITATIONS`, `ORPHAN_NUMBERS`, `TABLE_SANITY`, `KN_PCT_MISMATCH`, `CI_STAT_ANOMALY`, `CROSS_SECTION_DIFF`, `LOST_EQUATION`/`ACRONYM_CONFLICT` → `scan.json`), writes early `result.json`, prints `<6 KB` digest + `N` chunks. If 0 paras (`input_error`), jump to Step 4 (`"status":"input_error"`).

### 2. Read Chunks (STRICTLY ONE `read K` per call — NEVER chain `;`)
`python3 /skills/*/scripts/litqa.py read 1` ... `N` (`<7.4 KB`; logged for `coverage`; gated at `t>=420s` if 0 drafts). **Never chain `read 1; read 2`**. <=16 chunks: read ALL. >16: read Abstract, Methods, Results/Tables, Discussion, Limitations, Conclusion, then `grep` rest.

### 3. Sweep, `calc` & Absence Search (1–3 calls; batch with `;`)
Batch short `grep` and `calc` with `;` in ONE call (NEVER batch `read`):
- **`calc` (no mental math!)**: run `litqa.py calc` for `%` change, ratio, diff, sum, mean, F1, `k/n`, CI95, Welch `t2`, `chi2_2x2` (or `--expr`):
  `python3 /skills/*/scripts/litqa.py calc --op pct_change 21.3 24.1 --label "PCE gain" --reported "13.1%" --source "P18,P22"`. Cite ONLY verified final `"recompute":["R1"]` IDs (`final` exports only cited `R#`).
- **Sweep**: `grep` asked quantities across Abstract/Methods/Results/Tables/Footnotes/Discussion/Conclusion (`value, ±/CI/sign, unit, N, condition`); verify radars; `grep` EN synonyms for "was X reported?"; verify attributions & refute false premises; `show ID` (`ID@2` if >5.8k chars) for exact tables/quotes.

### 4. Write 1 Question + `final` in ONE Bash Call (3 calls total!)
Write `/app/work/litqa/ans_1.json` via heredoc **and run `final` in the same call**, then repeat for `ans_2.json`, `ans_3.json`:
```bash
cat > /app/work/litqa/ans_1.json <<'EOF'
{"question_id":"<id>","status":"answered | partial | insufficient_evidence | input_error",
 "answer":"<thorough answer in question language organized (a)...(b)... with values, units, conditions & caveats>",
 "conditions":["<material/hardware, dataset/split, temp/time, n, scope>"],
 "claims":[{"part":"a","text":"<checkable statement; exact terms, values & conditions>",
   "basis":"measured | author_interpretation | cited_prior_work | reader_inference",
   "recompute":["R1"],
   "evidence":[{"paragraph_id":"<id>","quote":"<verbatim row/sentence holding every reported number>"}]}],
 "not_reported":[{"part":"c","item":"<omitted item>","searched":"<regex>"}],
 "unanswered_parts":[{"part":"c","text":"<open item>","reason":"<why>"}],
 "conflicts":[{"what":"<disagreement>","a":{"paragraph_id":"","quote":""},"b":{"paragraph_id":"","quote":""},"resolution":"<value used & why>"}]}
EOF
python3 /skills/*/scripts/litqa.py final
```
Write **8–14 atomic claims/question** (no duplicates, no `TODO`/`TBD`; omit `"recompute"` unless citing `R#`; shortcut `"refs":["P12:2","@group"]`). `final` aligns `cm^2`→`cm²`, splits `"frag1 ... frag2"` into contiguous spans, and blocks on `QUOTE` (with verbatim hint) if a reported number is absent from your quote!

### 5. Fix Once If Needed, Then STOP & Summarize (0–1 calls)
- If `final` prints `FIX ...` (`FAILED`/`NUMBER`/`QUOTE`/`NOEVIDENCE`/`PART`/`PLACEHOLDER`), write tiny `/app/work/litqa/patch_1.json` (`{"question_id":"Q1","replace_claims":{"Q1-C3":{...}}}`) or fix the draft & re-run `final` (max 1–2 loops).
- **When `final` prints `DONE`** (or `t>=720s`): **STOP — no extra edits or `final` calls!** Output a **compact Chinese reply (~300–500 tok)**: per-question key answer (values, units, conditions, `[paragraph_id]`, `reported`/`inferred`, conflicts/gaps) + status, verification, coverage, `/app/output/` paths.

## Correctness Rules
1. **Direct citation & exact copy**: cover all `(a)(b)...`; cite **Tables+Footnotes** & **Methods** directly; repeat shared footnotes/errata per question; **never quote `--- | ---` or bare titles**; preserve exact terms, polarities, units, `±`, `n`, `p`.
2. **Every reported number MUST be in an attached quote**: prefer Tables/Results over Abstract (`final` blocks on `QUOTE`); math → `basis:"reader_inference"` + `"recompute":["R1"]` + source IDs.
3. **4-way `basis` & anti-dummy-quote** (`final` derives `kind`):
   - `measured`: paper's own measurements/methods/design (`reported`).
   - `author_interpretation`: mechanism, speculation, **limitation/caveat/future work**, claimed advantage (`reported`; keep hedges).
   - `cited_prior_work`: result attributed to another study (`reported`).
   - `reader_inference`: calculation, synthesis, causal critique, or **search-based absence** (`inferred`).
   - **No unrelated quotes**: quote ONLY a paragraph about that topic (limitation/scope/method used); silent 0-hit absence → `not_reported[]` (`searched` regex), NO dummy quote.
4. **Table↔Footnote & Errata**: cite BOTH paired IDs (`TABLE_NOTE_LINKS`, `ERRATA`); state what errata fix & leave unchanged.
5. **Conflicts & `status`**:
   - **Conflicts**: log BOTH sides in `conflicts[]`, adopt authoritative Table/Methods value. **Keep `status:"answered"` and `unanswered_parts:[]` when Table/Methods resolves an Abstract/text conflict/typo.**
   - `answered`: all asked parts addressed ("not reported" counts for "was X reported?" asks) → `unanswered_parts:[]`.
   - `partial`: ONLY when an asked item is unmeasured/missing (`not_reported`+`searched`) or `input_gap` hides paras → list **EACH** missing asked item **separately** in `unanswered_parts[]`.
   - `insufficient_evidence`: no asked part supported; `input_error`: 0 readable paras.
