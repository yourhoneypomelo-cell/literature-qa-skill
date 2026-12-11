---
name: literature-qa
description: "Required for every 文献智能问答 case (/input/case.json): read this SKILL.md first and execute its bundled scripts in order; do not solve by hand. Evidence-anchored scientific paper QA: answers every question and sub-question (a)(b)(c) using only supplied paragraphs with paper_id + paragraph_id + verbatim quote per claim, preserves values/units/conditions, separates measured facts, author interpretation, cited prior work and reader inference, verifies not-reported items via logged regex search, flags conflicts & arithmetic inconsistencies, and delivers result.json (+ /app/answers.json, answers.md, evidence_check.json, evidence-links.csv, verify_qa.py)."
license: MIT
metadata:
  version: "3.0.0"
  compatibility: "Python 3.9+ stdlib only (optional PyMuPDF/pdftotext for companion PDF)"
---

# Evidence-Anchored Literature QA (`literature-qa v3.0.0`)

**Start here.** Read this file completely, then run the bundled script in order. **Never read `scripts/*.py` source code, `references/`, or `templates/` during a case run**—everything you need is below. Never spawn subagents, never use web search or outside knowledge, and never `cat` full input files (tool stdout over 8 KB is pruned to first 4 KB + last 1 KB).

## Budget & Mount Guardrails

- **Hard limits**: 64 requests, 900 s, **16,384 tokens per reply including reasoning** (exceeding the cap terminates the session immediately). Target: **16–32 requests, <= 650 s**.
- **Script command (`L`)**: use `python3 /skills/*/scripts/litqa.py` (automatically matches `/skills/literature-qa`, `/skills/weekly-skill`, or any mount path; if the glob fails, resolve relative to this `SKILL.md` directory).
- **One question per reply**: write `/app/work/litqa/ans_1.json`, `ans_2.json`, ... **strictly one file per turn** (< 3k tokens each; keep pre-write reasoning short). Never generate all 3 questions in one reply.

## Workflow (5 Steps)

### Step 1: Prepare & Index (1 call)
```bash
python3 /skills/*/scripts/litqa.py prep
```
`prep` ingests `/input/case.json` and any referenced/companion files under `/input/` (JSON/JSONL/MD/TXT/CSV/XML/HTML/TeX/DOCX/PDF), validates `paragraph_manifest` (`input_gap`), splits each question into parts `(a)(b)...`, runs a **5-radar watchlist** (`TABLE_NOTE_LINKS`, `ERRATA`, `LIMITATIONS/UNMEASURED`, abstract/conclusion `ORPHAN_NUMBERS`, and table `TABLE_SANITY` Precision/Recall/F1 checks), immediately writes a contract-complete skeleton `/app/output/result.json` (+ `/app/answers.json`), and prints a compact `< 6 KB` digest with the chunk count.
- If `prep` prints `WARNING input_error` with 0 paragraphs: skip to Step 4 and write one draft per question with `"status": "input_error"` and the exact reason.

### Step 2: Read All Body Chunks Sequentially (one chunk per call)
```bash
python3 /skills/*/scripts/litqa.py read 1
python3 /skills/*/scripts/litqa.py read 2
```
Each chunk is strictly `<= 5,800` chars (`< 7.2 KB`, never pruned) and is logged to build honest `coverage`.
- Up to **16 chunks**: read ALL chunks (`read 1` .. `read N`). Do not re-read chunks.
- Over 16 chunks: read Abstract, Methods, Results/Tables, Discussion, Limitations, Conclusion chunks first, then `grep` the rest.
- While reading, note per question part `(a)(b)...`: exact `paragraph_id`, exact values/units/conditions, and exact words to quote (or span indices via `show ID --sents`).

### Step 3: Consistency Sweep, Premise Check & Absence Search (2–8 calls)
- **Search**: `python3 /skills/*/scripts/litqa.py grep 'regex'` (smart-case: lowercase = case-insensitive; any capital = case-sensitive; use `\b` for acronyms). Required for every "does the paper report / was X measured" sub-question using English synonyms.
- **Inspect table/long paragraph**: `python3 /skills/*/scripts/litqa.py show ID` (or `show ID@2` for >5,800-char paragraphs; add `--sents` to see sentence numbers `ID:1`, `ID:2` for compact `refs`).
- **Consistency & arithmetic sweep**: grep key asked quantities across abstract, body, tables, captions, footnotes, and conclusion. Confirm every `CHECK ORPHAN_NUMBERS` / `CHECK TABLE_SANITY` flag. Recompute every derived metric the paper states (drop %, fold change, ratio, F1 between P and R); a real mismatch beyond rounding is an `arithmetic` conflict.
- **Check question premises**: if a question attributes a claim to a specific place ("摘要中称...", "结论指出..."), grep that section. If the premise is false, explicitly state what that section actually says with a verbatim quote.

### Step 4: Write One Draft File Per Question (`/app/work/litqa/ans_1.json`, `ans_2.json`, ...)
Write **one question per reply** (optional shared bundles in `/app/work/litqa/source_groups.json`, e.g. `{"cond":["P6:1","P7:1"]}`, usable via `"refs":["@cond"]`):
```json
{
  "question_id": "<exact id from prep>",
  "status": "answered | partial | insufficient_evidence | input_error",
  "answer": "<clear answer in question language, organized (a)... (b)... with exact values, units, comparators, conditions & exclusions>",
  "conditions": ["<sample/material, process/hardware, dataset/split, temperature/time, n, simulation vs experiment>"],
  "claims": [
    {
      "part": "a",
      "text": "<one checkable statement in question language; never omit key facts expecting quote to carry them>",
      "basis": "measured | author_interpretation | cited_prior_work | reader_inference",
      "evidence": [{"paragraph_id": "<id>", "quote": "<verbatim 5-30 words from that paragraph>"}]
    }
  ],
  "not_reported": [{"part": "c", "item": "<what the paper omits>", "searched": "<regex grepped>"}],
  "unanswered_parts": [{"part": "c", "text": "<open item>", "reason": "<why>"}],
  "conflicts": [{"what": "<disagreement>", "a": {"paragraph_id": "", "quote": ""}, "b": {"paragraph_id": "", "quote": ""}, "resolution": "<which value used and why>"}]
}
```
*Dual evidence shortcut*: each claim accepts `"evidence":[...]` **and/or** compact `"refs":["P12:2","P13:1-2","@cond"]` (expanded to exact verbatim spans by `final`).

### Step 5: Finalize, Auto-Repair & Deliver (1 call, max 2 fix loops)
```bash
python3 /skills/*/scripts/litqa.py final
```
`final` merges all `ans_*.json`, expands `refs`/`@group`, verifies and auto-repairs quotes (wrong `paragraph_id` relocated; spacing/punctuation snapped to exact source via 5-level grounding with numeric-boundary protection), traces numbers with zero-FP Chinese/structural filtering, checks every part `(a)(b)...`, re-runs every `searched` regex, verifies dual-side `conflicts[]`, checks Table↔Footnote & Erratum pairing, adapts to any declared `output_contract`, builds read-log `coverage`, and atomically writes **`/app/output/result.json`**, **`/app/answers.json`**, **`/app/output/answers.md`**, **`/app/output/evidence_check.json`**, **`/app/output/evidence-links.csv`**, and **`/app/output/verify_qa.py`**.
- If `final` prints `FAILED` / `NUMBER` / `PART` / `MISSING` / `ABSENCE_HIT` lines: fix ONLY the affected `ans_*.json` and re-run `final` (**at most 2 loops**).
- If `final` prints `DONE`, OR `[CLOCK]` shows `t >= 720s` (remaining `<= 180s`): stop immediately and output a concise summary of answers, conditions, citations, gaps, and delivered files.

## Correctness Rules

1. **Cover every sub-question & no passive-in-quote**: every part letter `(a)(b)...` from `prep` needs at least one `claim`, `not_reported`, or `unanswered_parts` entry. Explicitly write every key number, unit, comparator, distractor exclusion, experimental condition, and scope limit in Chinese `answer` / `conditions` / `claims[].text`—never rely on an English quote alone. Each question must be self-contained (repeat shared table footnotes/errata/conditions in every question that relies on them).
2. **Preserve numbers & quote them**: copy values, units, signs, ± spreads, `n`, `p`, and comparators verbatim. Prefer Tables/Results over Abstract. Never convert units or compute inside a `measured` claim; put every calculation or cross-paragraph comparison in a separate `basis: "reader_inference"` claim showing the formula ("按原文计算..."). Ensure multi-digit/decimal numbers cited in a reported claim appear inside at least one of its quotes (e.g., exact table row `Model B | Dataset 2 | 0.874±0.012`).
3. **4-way `basis` separation** (`final` derives strict `kind` = `reported` / `inferred`):
   - `measured` → paper's own measured/experimental/design facts (`reported`).
   - `author_interpretation` → authors' explanation, mechanism, attribution, or claimed advantage (`reported`; explicitly attribute as "作者认为/推测/归因于..." and keep hedges).
   - `cited_prior_work` → value or finding attributed to another reference (`reported`; explicitly mark "作者引述前人研究...").
   - `reader_inference` → your calculation, synthesis, causal-boundary critique, or absence conclusion (`inferred`).
4. **Table↔Footnote & Errata**: whenever citing a Table with a `TABLE_NOTE_LINKS` footnote/unit note or an `ERRATA` paragraph, cite BOTH paragraphs in that question and state what the erratum fixes and leaves unchanged.
5. **Not reported vs. gap & conflicts**:
   - If the paper omits X (after `grep` with English synonyms): state "论文未报告/未提供 X" as a `reader_inference` claim (cite a limitation/method paragraph only if topically relevant; never cite an unrelated paragraph) AND add a `not_reported` entry with the `searched` regex; if a part asks for a missing numeric value or truncated section (`input_gap`), list it in `unanswered_parts` and set `status: "partial"` (or `"insufficient_evidence"`).
   - If two sections/tables disagree without an explicit erratum: record both verbatim sides in `conflicts[]`, explain which value (typically Table/Methods) you rely on and why, and never present a disputed value as undisputed fact.

## Exception Handling

| Condition | Script behavior | Your action |
|---|---|---|
| Missing/corrupt `case.json` or 0 paragraphs | `prep` prints `input_error`; skeleton marks `input_error` | Write `status: "input_error"` drafts; never invent content |
| `paragraph_manifest` has missing IDs | `prep` prints `input_gap` listing missing IDs | Treat missing IDs as unreadable; list affected parts in `unanswered_parts` |
| Unnumbered paragraphs | Synthesizes positional IDs with warning | Cite synthesized IDs exactly as printed |
| Paragraph `> 5,800` chars | Segments as `show ID@2`, `@3` | Read every segment you cite |
| Wrong `paragraph_id` or minor quote drift | `final` auto-repairs & logs in `evidence_check.json` | No action unless `FAILED`; on `FAILED`, recopy exact words |
| Budget `t >= 720s` | Skeleton or last `final` stays valid on disk | Run `final` once with completed drafts and stop |
