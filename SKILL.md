---
name: literature-qa
description: 根据带段落编号的英文科研论文回答同一案例的中文问题，通过单轮全景巡检、逐题分步紧凑草稿与确定性回填审校，防单步 16k 截断，输出带逐字原文证据、成立条件、状态边界与真实阅读覆盖的结构化结果。适用于阅读 04 及同类文献问答。
---

# 带原文证据的文献问答（literature-qa v2.2.0）

仅依据给定论文文本与任务说明作答，严禁编造数据、外推未测结论或伪造引文。零第三方依赖（Python 3.12 标准库 + `scripts/litqa.py`、`scripts/caseio.py`）。

- **路径与执行约定**：用 harness 传入的 Skill 根目录设 `SKILL_ROOT`，默认 `/skills/literature-qa`。Linux/Harbor 用 `python3`（Windows 本地用 `python`；脚本内置 UTF-8 输出）。输入 `/input/case.json`，主输出 `/app/output/result.json`；**仅当运行提示明确要求旧路径时**，对 `build` 追加 `--mirror /app/answers.json`。

## 零、防 16k 中止与省步铁律（先读，违者极易零产物中止）

1. **严禁阅读 `scripts/*.py` 源码，也不要预先通读 `references/` 或模板文件**：本文件已含全部命令与字段；若草稿有误，`build` 会直接报精确位置与原因。
2. **强制逐题分步写盘（每步只写 1 道题，严禁单步生成全部 3 题）**：思维链 + 工具调用合计受 16,384 token 单步硬上限约束，一旦超限整个会话立即中止。必须逐题写入 `/tmp/litqa_parts/<question_id>.json`（每题精炼 **3–6 条** 论断），单步控制在 ~1–2k 输出 token。
3. **紧凑 `refs` 优先，免手填 `source_key`/`coverage`，`calc` 纯可选**：每条论断写 `"refs":["P12:3","P13:1-2"]` 让 `build` 自动回填原段号与逐字英文引文，**禁手抄长引文**。`build --parts` 自动补全 `source_key` 并由 `--state` 自动生成真实 `coverage`。算术直接列式算准（必要时用 1 行 `python3 -c` 验算）并标 `kind:"inferred"` 即可，无须手写复杂 `calc` 结构。

## 一、主流程：巡检 → 逐题写盘 → 合并审校落盘（约 5–6 步）

### Step 1：全景巡检（一次获取全文、证据图谱、高风险雷达、暂存目录与时钟）

```sh
litqa="${SKILL_ROOT:-/skills/literature-qa}/scripts/litqa.py"
python3 "$litqa" inspect --case /input/case.json --parts /tmp/litqa_parts --state /tmp/litqa_state.json
```

核查四个区块：
1. **头部元数据与问题**：确认 `case_id`、`paper_id`、`material_version`、全部 `question_id` 及其子问、以及 `input_issues`。
2. **`[CLOCK]`**：显示 `mode=full` 时全文已一次输出，**勿再重复调用 `read`**；仅当超长论文（>32 KB）显示 `mode=targeted` 或需复核未读章节/同义词时，按需执行：
   `python3 "$litqa" read --case /input/case.json --section "Discussion" --state /tmp/litqa_state.json`（支持 `--pid` / `--find` / `--page`，单次默认 `7600` 字符防截断；单次 `--find` 零命中不可断言“未提及”）。
3. **`[EVIDENCE MAP]`**：按题给出的高相关段落、表格与章节定位线索。
4. **`[WATCHLIST]`（四大高频失分雷达，逐项必核）**：
   - `TABLE_NOTE_LINKS`：主表与关联表注、单位、样本量脚标及勘误关联小节。
   - `ERRATA_CORRECTIONS`：显式勘误或更正声明。
   - `LIMITATIONS_UNMEASURED`：作者明言未测/未评估范围。
   - `POTENTIAL_CONFLICTS`：同口径潜在数值或结论冲突。

### Step 2–4：逐题写入 `/tmp/litqa_parts/<question_id>.json`（每步严格只写 1 题）

用文件写入工具或简短 heredoc，**分步**将每道题写入 `/tmp/litqa_parts/Q1.json`、`/tmp/litqa_parts/Q2.json`、`/tmp/litqa_parts/Q3.json`（按实际 `question_id` 命名）。若多题共享条件，可另写 `/tmp/litqa_parts/source_groups.json`（如 `{"cond":["P6:1","P7:1"]}`），在论断 `refs` 中写 `"@cond"`。

- **紧凑 `refs` 语法**：`"P12:2"`（单句）、`"P12:2-4"`（连续多句）、`"P12"`（短段整段）、`"R5"`（全局行号）、`"@group"`（引用共享组）。仅需截取句内极短子串时，可改写 `"evidence":[{"paragraph_id":"P12","quote":"原文逐字子串"}]`。
- 每题仅需 6 个字段：`question_id`、`answer`、`conditions`、`status`、`claims`（每条含 `text`、`kind`、`refs`）、`unanswered_parts`。无需填写 `claim_id`、`source_key` 或 `coverage`。

### Step 5：一键合并、原文回填、审校与原子落盘

```sh
python3 "$litqa" build --case /input/case.json --parts /tmp/litqa_parts --out /app/output/result.json --state /tmp/litqa_state.json
```

`build` 自动合并全部单题文件、保留输入标识、展开 `refs`/`@group`、校验逐字引文与数字边界、从 `--state` 生成真实 `coverage`、执行软硬分级审校并原子写入 `--out` 完成回读（也兼容单文件 `--draft /tmp/litqa_draft.json`）。独立复核命令：`python3 "$litqa" check --case /input/case.json --result /app/output/result.json`。

## 二、核心答题与证据规则

1. **子问全覆盖、中文显式落纸与单题自足**：
   - 保留全部原 `question_id`，拆分并逐一回答每个子问。
   - **严禁“引文代答”（No Passive-in-Quote）**：凡影响结论或回答边界的关键信息——包括**干扰组/列的识别与排除**、**完整实验条件**（表面粗糙度、试样尺寸、温度、精度、batch size、decode-only vs prefill 等）、**勘误不受影响范围**、**局限性适用边界**与**作者核心解释**——必须**显式写入中文 `answer`、`conditions` 或 `claims[].text`**，切忌仅挂英文 `refs` 而省略中文陈述。
   - **单题自足与条件必入证**：复核任一题时视其他题不可见。写入 `conditions[]` 的每项关键实验/硬件/表面/口径条件，以及该题依赖的主表、表注、基线/训练定义（含 Abstract/Methods）、局限性与勘误，均须在**本题 `claims[].evidence`** 中有对应原文引证。
2. **主表与表注双入证、勘误、未测与冲突处置**：
   - **主表与表注双入证**：定量结果在主表（`Table N`）汇总时，须**同时引用主表段与对应 `TABLE_NOTE_LINKS` 表注段**（即使正文已转述，也切忌只引正文+表注而漏主表）；图结论必核图注。
   - **显式勘误**：仅当勘误明确指代旧值时采用更正值，并**同时引用全部被修正的表格/正文段与勘误段**，在中文中交代更正原因及不受影响范围。
   - **明确未测 vs 未提及**：明言未测（如 `not measured`）须引原句并标 `reported`，若问题索要具体测量值须将缺值写入 `unanswered_parts`；通篇未提及须复核正文后写明未报告，并附 `inferred` 论断记录全文核查边界。
   - **内部冲突**：同口径下两处原文矛盾且无显式勘误时，不得擅自二选一；须并列双方数值、条件及各自 `paragraph_id`，将未决差异写入 `unanswered_parts`。
3. **三层认知严格分离**：
   - **论文实测/设计事实** → `kind: "reported"`，保留数值、正负误差、单位、对照组与成立条件。
   - **作者解释/假说/推测** → `kind: "reported"`，中文**必须显式归因**为“作者认为/推测/提出/归因于……”，严禁写成直接实测事实。
   - **模型计算/跨段比较/因果边界** → `kind: "inferred"`，列出完整算式或前提并引用支撑每一项前提的原句。相关性或先后顺序不等于因果；同一子问既问事实又问含义时拆为至少一条 `reported` 与一条 `inferred`。
4. **状态诚实规则**：
   - `answered`：全部子问完整有据，`unanswered_parts` 为 `[]`。
   - `partial`：部分子问已答、部分缺材料或存在未决冲突，`unanswered_parts` 为**纯字符串数组**，逐项写清缺口与原因。
   - `insufficient_evidence`：核心问题无可用依据，保留题号并写清缺口与已查范围。
   - `input_error`：输入无法解析或缺失正文/问题。

## 三、`[AUDIT]` 处置与 `[CLOCK]` 预算纪律

- **退出码 `0` 且 `[AUDIT] NONE`**：有效结果已落盘并通过回读，**立即停止**，输出简洁中文总结，禁多余重试。
- **退出码 `0` 且有 `[AUDIT]` 软告警**（如漏引主表或表注、`reported` 数值不符、缺条件、`kind` 疑点、冲突未覆盖）：仅对**真实遗漏**修补**单个**受影响的 `/tmp/litqa_parts/Q*.json`（**1–2 轮封顶**）后重跑 `build`。
- **退出码 `2`**：硬性 Schema/引文错误（程序保护此前已写出的有效 `--out`），按报错修补对应 `Q*.json` 后重跑 `build`。
- **`[CLOCK]` 护栏**：剩余 `< 90s` 或请求紧张时，**严禁大改或重读全文**，保留已落盘的有效 `--out` 收尾。

## 四、异常输入兜底（Fallback）

未知但可读 JSON 布局可映射后走主流程；文件缺失、JSON 损坏或无可用正文/问题时立即执行：

```sh
python3 "$litqa" fallback --case /input/case.json --out /app/output/result.json --reason "说明失败路径与解析原因"
```

## 五、单题草稿最小示意（自拟示例，非正式评测结果）

设自拟案例含 `P2`（条件，2 句）、`P4`（Table 1：原始 PA 8.0 LMH/bar；0.05 wt% GO-PA 12.4 LMH/bar）、`P5`（表注：n=3 均值±SD），写入 `/tmp/litqa_parts/Q1.json`：

```json
{
  "question_id": "Q1",
  "answer": "标准条件下 0.05 wt% GO-PA 渗透率为 12.4 ± 0.5 LMH/bar，较原始 PA（8.0 ± 0.4）增加 4.4 LMH/bar，相对增幅为 (12.4 - 8.0) / 8.0 × 100% = +55.0%。",
  "conditions": ["0.6 MPa、25 °C、pH 7.0、1000 mg/L Na2SO4，n = 3 均值 ± SD"],
  "status": "answered",
  "claims": [
    {"text": "标准条件下（0.6 MPa、25 °C、pH 7.0、n = 3）原始 PA 为 8.0 ± 0.4 LMH/bar，0.05 wt% GO-PA 为 12.4 ± 0.5 LMH/bar。", "kind": "reported", "refs": ["P2:1-2", "P4:1", "P5:1"]},
    {"text": "以原始 PA（8.0）为基准，相对增幅为 (12.4 - 8.0) / 8.0 × 100% = +55.0%。", "kind": "inferred", "refs": ["P4:1", "P5:1"]}
  ],
  "unanswered_parts": []
}
```

运行 `build --parts /tmp/litqa_parts` 后，程序自动回填 `paragraph_id` 与逐字 `quote`、生成唯一 `claim_id` 与真实 `coverage` 并原子落盘。完整示例与规范见 `examples/minimal/`、`references/`（正常答题无需通读）。
