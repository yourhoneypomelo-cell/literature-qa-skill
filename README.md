# literature-qa v2.2.0 — 带原文证据的文献智能问答 Skill

`literature-qa`（版本 **2.2.0**）面向科研文献核查与 Harbor / Bohrium 评测，针对带段落编号的英文科研论文与中文问题，执行“**全景巡检 → 逐题分步紧凑草稿（`--parts` 防单步 16k 截断）→ 确定性原文回填与审校原子落盘**”流程，输出带逐字原文证据、成立条件、三层认知分类、状态边界与真实阅读覆盖的结构化 JSON。

## 一、运行环境与零外部依赖

- **依赖**：仅需 Python `3.12+` 标准库（Harbor 镜像内置 Python `3.12.1`）与标准 Shell；**零第三方依赖**，完全离线运行，不访问网络，无未说明本地文件。
- **预算适配**：面向离线快速模型（如 `deepseek-v4.1-flash-1017`）与 Harbor 预算（64 请求、单次 16384 输出 token、900 秒、2 CPU / 4 GiB）优化。

## 二、目录结构

```text
submission/
├── SKILL.md                      # Agent 入口路由与三轮主流程规程
├── README.md                     # 本说明：依赖、调用、I/O、FAQ、限制与自检
├── SUBMISSION.md                 # 5 维 16 项评分映射、改进机制、边界与验证声明
├── scripts/
│   ├── litqa.py                  # 主 CLI（inspect / read / build / check / fallback、证据图谱与高风险雷达）
│   └── caseio.py                 # 通用多结构输入解析、分句索引、片段切片与损坏输入抢救
├── templates/
│   └── draft.template.json       # 标准草稿 JSON 模板（source_groups / calc / refs）
├── references/
│   ├── output-schema.md          # 输出 Schema、状态矩阵、三层认知与 coverage 规范
│   └── domain-rules.md           # 通用及三大理工科领域阅读不变量
├── examples/minimal/
│   ├── case.json                 # 自拟最小合成案例（示意，非正式评测案例）
│   ├── draft.json                # 紧凑引用草稿（P_ID:S、P_ID:S1-S2、@group、calc）
│   ├── result.example.json       # 与上述草稿严格一致的标准输出示意
│   └── run_example.sh            # 端到端离线可运行脚本（产物写 /tmp）
└── tests/
    └── verify_skill.py           # 离线确定性回归验证脚本（随完整包提供）
```

## 三、独立调用方式

### 3.1 Harbor 容器调用

平台挂载目录为 `/skills/literature-qa`，输入 `/input/case.json`，主输出 `/app/output/result.json`：

```sh
litqa="${SKILL_ROOT:-/skills/literature-qa}/scripts/litqa.py"

# Step 1：一次获取全文/索引、[EVIDENCE MAP]、[WATCHLIST]、暂存目录与 [CLOCK]
python3 "$litqa" inspect --case /input/case.json --parts /tmp/litqa_parts --state /tmp/litqa_state.json

# Optional Step 1b：仅在超长论文（>32 KB）进入 mode=targeted 或重点补读时执行（默认单页 7600 字符防裁剪）
python3 "$litqa" read --case /input/case.json --section "Discussion" --state /tmp/litqa_state.json
# 其他筛选：--pid P12 | --find "term" | --page N

# Step 2–4：逐题写入 /tmp/litqa_parts/Q1.json、Q2.json、Q3.json（每步仅写 1 题防 16384 token 硬中止）

# Step 5：一键合并单题 + 原文逐字回填 + 自动 coverage + 审校原子落盘与回读校验
python3 "$litqa" build --case /input/case.json --parts /tmp/litqa_parts --out /app/output/result.json --state /tmp/litqa_state.json
# 也兼容单文件模式：--draft /tmp/litqa_draft.json；仅当运行提示明确要求旧路径时追加：--mirror /app/answers.json
```

### 3.2 本地 CLI 子命令速查

在本地解压目录将 `SKILL_ROOT` 设为本目录即可独立运行：

| 子命令 | 作用 | 核心参数 |
|---|---|---|
| `inspect` | 解析输入、输出分句全文/证据图谱/风险雷达/时钟并生成草稿骨架 | `--case`、`--draft`、`--state` |
| `read` | 长文定向补读章节、段号、字面词或页码并记入 `--state` | `--case`、`--state`、`--section`/`--pid`/`--find`/`--page` |
| `build` | 展开 `refs`/`@group`、算绑定 `calc`、12 项审校、原子写出并回读 | `--case`、`--draft`、`--out`、`--state`、可选 `--mirror` |
| `check` | 对已有结果文件执行独立 Schema 与逐字引文定位复核 | `--case`、`--result` |
| `fallback` | 输入缺失或损坏时生成合规 `input_error` 结构化输出 | `--case`、`--out`、`--reason` |

## 四、输入输出契约摘要

- **输入**：`case_id`、`paper_id`、`material_version`、`task`、`paragraphs[]`（`paragraph_id`、`section`、`text`）与 `questions[]`（`question_id`、`question`）；支持常见字段变体容错。
- **输出**：原样保留 `case_id`、`paper_id`、`material_version`；逐题返回 `answers[]`（`question_id`、`answer`、`conditions[]`、`status`、`claims[]` 含 `claim_id`/`text`/`kind`/`evidence[]`、`unanswered_parts[]`）及 `coverage`（`read_sections`、`unread_sections`）。详见 [`references/output-schema.md`](references/output-schema.md)。

## 五、目标用户与可迁移场景

- **目标用户**：理工科科研人员、期刊/基金同行评审人、文献调研与综述分析师、受预算约束的文献阅读 Agent。
- **迁移能力**：不绑定“阅读 04”三案例，可直接迁移至材料表征复核、AI/系统论文性能对比、环境与催化机理审稿、技术报告与临床方法边界审计等任何“带编号英文段落 + 定向核查问题”任务，并可按学科扩充 [`references/domain-rules.md`](references/domain-rules.md)。

## 六、离线自检与验收

在 Skill 根目录执行（不修改源目录文件）：

```sh
sh examples/minimal/run_example.sh   # 自拟最小端到端示意流程（产物写入 /tmp）
python3 tests/verify_skill.py        # 离线确定性回归与合规检查套件
```

> `examples/minimal/` 中的输入、草稿与输出均为**自拟示意示例**，仅演示接口与流程，不作为正式评测成绩。

## 七、常见问题（FAQ）

1. **超长论文（>32 KB）怎么处理？** `inspect` 在 `[CLOCK]` 中自动切入 `mode=targeted`，先提供全量元数据、`[EVIDENCE MAP]` 与 `[WATCHLIST]`，再用 `read --section/--pid/--find/--page` 按需补读。
2. **原文冲突与勘误如何区分？** 显式勘误明确指代旧值时采用更正值并同时引用原段与勘误段；同口径未决内部冲突须并列双方数值、条件及各自 `paragraph_id`，将未决部分写入 `unanswered_parts`。
3. **“明确未测”和“未提及”有何区别？** 原文写明未测须引原句证实，若问题索要测量值则记入 `unanswered_parts`；通篇未提及须复核未筛选正文与表注后再声明未报告。
4. **遇到未知 JSON 布局或损坏输入怎么办？** 可读未知布局先保真映射到兼容视图或按 Schema 直接落盘；无法解析或缺失内容时立即调用 `litqa.py fallback` 输出合规 `input_error`。
5. **`[AUDIT]` 会不会误报导致死循环？** 不会。`build` 仅对硬性 Schema/逐字定位/非法绑定错误返回退出码 `2`（且保护已有有效 `--out`）；软审校提示以退出码 `0` 输出，有效文件已安全落盘，模型最多定点修补 1–2 轮。

## 八、已知限制（Known Limitations）

1. **纯离线文本范围**：仅处理结构化文本（摘要、正文、表格文字、图注、参考文献著录），不做 PDF 解析、图像像素 OCR、补充附件读取或联网检索。
2. **语义判断边界**：脚本确定性核验覆盖结构、逐字引文、数值/表注联动、算式绑定与覆盖记录，但深层语义蕴含与复杂科学逻辑仍依赖底层模型能力。
3. **正式评测状态**：正式隐藏三案例与新预算（64 请求 / 16384 token / 900s）下的白板对照及 100 分评定由平台独立 verifier 生成，离线自检不代表正式评测成绩。
