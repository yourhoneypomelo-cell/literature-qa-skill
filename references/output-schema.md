# 输出契约与草稿规范（Output Schema & Draft Specification）

本文档定义 `literature-qa` v2.2.0 的最终结构化输出（`/app/output/result.json`）及草稿中间文件（`/tmp/litqa_draft.json`）的权威字段、状态判定、认知分类与覆盖度规范。

---

## 1. 最终输出 Schema（`/app/output/result.json`）

### 1.1 顶层对象

| 字段 | 类型 | 必需 | 规范要求 |
|---|---|:-:|---|
| `case_id` | `string` | 是 | 与本次输入 `/input/case.json` 的 `case_id` 完全一致 |
| `paper_id` | `string` | 是 | 与本次输入的 `paper_id` 完全一致，用于与 `paragraph_id` 共同唯一定位来源 |
| `material_version` | `string` | 是 | 与本次输入的 `material_version` 完全一致 |
| `answers` | `array<AnswerItem>` | 是 | 按输入问题顺序逐题返回，覆盖所有 `question_id`，不得遗漏无法回答的问题 |
| `coverage` | `CoverageObject` | 是 | 如实反映本次会话已审阅与未审阅的章节/段落范围及原因 |

### 1.2 `answers[]` 单题对象

| 字段 | 类型 | 必需 | 规范要求 |
|---|---|:-:|---|
| `question_id` | `string` | 是 | 原样保留输入问题编号（如 `"Q1"`） |
| `answer` | `string` | 是 | 完整、自足的中文回答，覆盖全部子问；保留数值、单位、比较对象、实验条件及不确定性说明 |
| `conditions` | `array<string>` | 是 | 结论成立条件与范围清单（对象、分组、样本量、温压/光源/硬件、口径或限制）；输入失败时可为空数组 |
| `status` | `string` | 是 | 枚举值：`answered`、`partial`、`insufficient_evidence`、`input_error` |
| `claims` | `array<ClaimItem>` | 是 | 主要论断列表；每条论断附对应 `evidence[]`；若整题无任何可定位原文支撑（如完全未提及或输入损坏），可为空列表并在 `unanswered_parts` 说明 |
| `unanswered_parts` | `array<string>` | 是 | 逐项列明未答子问及原因；`status == "answered"` 时必须为空列表 `[]` |

### 1.3 `claims[]` 与 `evidence[]`

| 字段 | 类型 | 必需 | 规范要求 |
|---|---|:-:|---|
| `claim_id` | `string` | 是 | 题内唯一编号（如 `Q1-c1`、`Q1-c2`）；草稿中可省略，由 `litqa.py build` 自动生成 |
| `text` | `string` | 是 | 单条可独立核查的中文论断文本 |
| `kind` | `string` | 是 | 枚举值：`reported`（原文直接报告的事实或作者明确陈述的解释）或 `inferred`（模型基于原文前提做出的计算、比较或边界推断） |
| `evidence` | `array<EvidenceItem>` | 是 | 非空证据列表；每项含 `paragraph_id`（输入中真实存在的原段号）与 `quote`（该段落中的连续逐字英文短引文） |

> **单题自足原则**：评审逐题核查时，每一题的 `conditions` 与 `claims[].evidence` 必须独立支撑该题的全部数值与口径。若 Q2 的读数依赖 Q1 已引用过的表注、单位、样本量或勘误段，Q2 必须再次完整引用该段（推荐在草稿中通过 `source_groups` + `@group` 复用展开）。

---

## 2. `status` 状态判定矩阵

| `status` | 判定条件 | `unanswered_parts` 要求 | 典型场景 |
|---|---|---|---|
| `answered` | 该题所有子问均有充分原文依据完整回答，无未决冲突或缺失值 | 必须为 `[]` | 1. 全部数值、条件、机制与比较均可定位。<br>2. 问题本身询问“论文是否测量了 X”，而论文明确声明未测（引原句即完整回答了“是否测过”）。 |
| `partial` | 至少一个子问已获有效回答，且至少一个子问因材料未报告、明确未测或原文存在未决冲突而无法确定 | 非空；逐项写清缺失的子问及具体原因 | 1. 问“性能变化及 24 h 长期稳定性数值”，前者有数据、后者论文明确未测。<br>2. 同口径两处数据存在内部冲突且无显式勘误，并列双方出处后将冲突值列为未决部分。 |
| `insufficient_evidence` | 整题核心问题在已核查材料中均缺乏可定位依据（含明确未测且问题只索要该测量值，或通篇未提及） | 非空；说明缺失内容及已核查范围 | 1. 问题只问某个论文完全未提及的参数。<br>2. 仅查到相关背景但无任何支持结论的实测或陈述依据。 |
| `input_error` | 输入文件缺失、JSON 损坏、缺关键正文/问题字段且无法恢复 | 非空；写明失败路径与具体解析错误 | 由 `litqa.py fallback` 生成或按本规范手动落盘，严禁编造答案或引用。 |

---

## 3. 三层认知分类决策表（Epistemic Separation）

| 信息类型 | `kind` | 中文表述要求 | 引文要求 | 示例 |
|---|---|---|---|---|
| **1. 论文实测与实验设计事实**<br>（数值、误差、分组、样本量、表征观测、显式未测声明） | `reported` | 直接准确陈述，保留精确数值、正负误差、单位、测试条件与对照组 | 引用对应方法段、结果段、表格段及关联表注/图注 | “在 0.6 MPa、25 °C 下（n = 3），0.05 wt% GO-PA 纯水渗透率为 12.4 ± 0.5 LMH/bar。” |
| **2. 作者解释、假说与机制推测**<br>（原文 Discussion/表注中 `attribute to`、`may be due to`、`suggest` 等） | `reported` | **必须显式归因**为“作者认为 / 作者推测 / 作者归因于……”，不得写成已证实的直接实测事实 | 引用作者陈述该解释的原句 | “作者将渗透率提升归因于表面亲水性增强和层间纳米通道。” |
| **3. 模型推演、计算与边界判断**<br>（差值、相对增减、倍数、跨段比较汇总、相关性不等于因果的边界判断） | `inferred` | 写明算式或推理前提，交代比较基准、分母与结论适用边界 | 引用支撑**每一项前提**的原句（可用 `calc` 操作数绑定自动补充） | “以原始 PA 均值 8.0 为基准，0.05 wt% GO-PA 相对增幅为 (12.4 - 8.0) / 8.0 × 100% = 55.0%。” |

> **拆分规则**：若同一子问既询问论文中的事实（如实验设计与读数），又询问其含义或比较结果（如相对差异、是否支持因果），应拆为至少一条 `reported` 论断与一条 `inferred` 论断；两条论断允许引用重叠的原文证据。

---

## 4. `coverage` 阅读范围诚实规范

```json
"coverage": {
  "read_sections": ["Abstract", "Methods", "Results", "Table 1", "Table 1 Note", "Discussion"],
  "unread_sections": [
    {"section": "Supplementary Note S1", "reason": "本次未展示且与三题均无关"}
  ]
}
```

1. **`read_sections`**：字符串列表，仅记录本会话**实际审阅过**的原章节名或精确段落范围。
   - 在 `inspect` 返回 `mode=full` 时，全文已完整展示，可列出实际核读的章节。
   - 在 `mode=targeted` 下若只检索读取了某章节中的表注或局部段落，**只能如实写该表注或段落范围**，严禁把未通读的整章写入 `read_sections`。
   - `litqa.py build` 会结合 `--state` 中保存的会话读取轨迹核对 `coverage` 真实性。
2. **`unread_sections`**：推荐对象数组 `{"section": "...", "reason": "..."}`（亦可兼容简洁说明字符串）；全部已读时为 `[]`。

---

## 5. 草稿紧凑引用与 `calc` 算子规范

在 `/tmp/litqa_draft.json` 中，每条论断可通过 `refs`（推荐）或直接 `evidence` 指定依据：

- **紧凑 `refs` 语法**（由 `litqa.py build` 确定性回填为逐字 `evidence[]`，压缩输出 token 并消除抄写幻觉）：
  - `"P12:2"`：段落 `P12` 的第 2 句
  - `"P12:2-3"`：段落 `P12` 的第 2 至第 3 句（连续区间）
  - `"P12"`：段落 `P12` 整段（建议仅用于单句或短段）
  - `"R5"`：`inspect` / `read` 输出的全局行号 `R5`
  - `"@group"`：展开草稿根层 `"source_groups": {"group": [...]}` 中定义的共享引用组
- **直接 `evidence` 备选**：`[{"paragraph_id": "P12", "quote": "verbatim text"}]`，用于确需截取句内极短子串时，同样会接受原文逐字子串校验。
- **确定性 `calc` 算子**（在单题内定义 `"calc": {"k": {"op": "...", "a": ..., "b": ..., "places": 1}}`，并在 `answer` 与至少一条 `inferred` 论断中使用 `{{k}}`）：
  - 支持运算：`difference`（`a - b`）、`abs_diff`（`|a - b|`）、`sum`（`a + b` 或数组求和）、`mean`（均值）、`product`（`a * b`）、`ratio`（`a / b`）、`percent`（`a / b * 100`）、`drop_pct`（`(a - b) / a * 100`）、`change_pct`（`(b - a) / a * 100`）、`fold_change`（`b / a`，以 `a` 为基准）。
  - 操作数绑定：`{"ref": "P12:1", "literal": "25", "context": "5 bare seals (25%)"}`，程序核验 `literal` 在 `ref` 指定原句及可选连续 `context` 中精确存在，并将该来源自动补入引用 `{{k}}` 的 `inferred` 论断。
