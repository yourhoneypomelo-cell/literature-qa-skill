# Domain Rules — Evidence-Anchored Scientific Literature QA (`v5.0.3`)

This reference supplements `SKILL.md` for human reviewers and offline auditing. During live Harbor execution, `SKILL.md` already contains all mandatory rules.

## 1. Epistemic Stratification (`basis` → `kind`)

Every claim in `answers[].claims[]` declares an explicit `basis`, which `scripts/litqa.py final` deterministically maps to the schema-level `kind` enum (`reported` | `inferred`):

| `basis` | Mapped `kind` | Meaning & Mandatory Phrasing |
|---|---|---|
| `measured` | `reported` | Direct experimental measurement, table entry, experimental design fact, or explicit non-measurement reported by the paper. Copy numbers, units, ± spreads, `n`, `p`, and comparators verbatim. |
| `author_interpretation` | `reported` | Authors' proposed mechanism, explanation, attribution, or recommendation. Must be attributed explicitly in Chinese ("作者认为/推测/归因于...") while preserving hedging ("may/suggest" → "可能/表明"). |
| `cited_prior_work` | `reported` | Numerical benchmark or statement attributed by the paper to another study. Must state "作者引述前人研究..." so it is never confused with the paper's own measurements. |
| `reader_inference` | `inferred` | Any derived calculation (difference, percentage drop, fold change, ratio), cross-section synthesis, causal-boundary critique, or absence conclusion backed by `grep`. Always state the formula or premise explicitly. |

## 2. No Passive-in-Quote & Self-Contained Answers

- **No Passive-in-Quote**: Every fact that changes correctness or scope—distractor exclusion, surface/hardware/batch/temperature/time conditions, unaffected scope of an erratum, limitation bounds, and author attribution—must appear explicitly in Chinese inside `answer`, `conditions[]`, or `claims[].text`. Never rely on an attached English quote to implicitly convey omitted conditions.
- **Per-Question Self-Containment**: Each question's `claims[].evidence` must be independently verifiable if all other questions are hidden. Reuse shared footnotes/conditions across questions (via direct quotes or `@group` refs).

## 3. Tables, Footnotes, Errata & Arithmetic Consistency

- **Bi-directional Table↔Footnote Pairing**: Whenever citing a numerical result from `Table N`, cite both the table row/paragraph and any linked footnote/unit/sample-size note flagged by `WATCH TABLE_NOTE_LINKS`.
- **Errata**: Adopt a corrected value only when an explicit erratum targets the original value; cite both the original paragraph/table and the erratum paragraph, noting what changed and what remains unaffected.
- **Arithmetic & Cross-Section Conflicts**: Recompute stated derived metrics (drop %, ratio, fold change, harmonic-mean F1 from Precision/Recall) and inspect `CHECK ORPHAN_NUMBERS` / `CHECK TABLE_SANITY`. When two locations disagree without an explicit erratum, record both verbatim quotes in `conflicts[]`, prefer the primary Table/Methods value with explicit justification, and never present disputed values as undisputed fact.
- **Question Premise Check**: If a question attributes a claim to a specific section (e.g., "摘要中称..."), verify with `grep`. If the premise does not hold, state clearly what that section actually says with a verbatim quote.

## 4. Honest Statuses & Absence Verification

- `answered`: Every sub-question `(a)(b)...` is addressed with verified evidence. Documented "not reported" answers backed by `not_reported[].searched` regex count as valid answers when the question asks whether X was reported/performed.
- `partial`: At least one sub-question remains open (missing value, truncated input / `paragraph_manifest` gap, unresolved conflict, or unverified quote). Every open item must appear in `unanswered_parts[]` with an explicit reason.
- `insufficient_evidence`: The supplied material does not address the question at all; list checked scope in `unanswered_parts[]` and `not_reported[]`.
- `input_error`: Missing/unreadable `case.json`, zero paragraphs, or unreadable companion document. Never fabricate answers or citations.
