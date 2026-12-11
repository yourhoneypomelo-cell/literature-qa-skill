# 参赛提交说明 — `literature-qa` v5.0.2（阅读 04 · 文献智能问答 Skill）

## 1. 好任务：瞄准基础 Agent 在论文问答中的 6 类高频硬伤

在 `64 请求 / 900 秒 / 单步 16,384 tokens（含推理）/ 8,192 B 工具输出剪枝 / 离线沙箱` 约束下，基础 Agent 处理科研论文多子问问答时的高频失分集中在 6 处：
1. **所有工具输出超过 `8,192 B` 均被硬截断**（含 `skill`、`read`、`bash`），单次直读长论文或超长 `SKILL.md` 会直接丢失中后段；
2. **节奏失衡**：短论文上多余的探索/工具仪式拖慢效率分，长论文上单步全写撞穿 `16,384` token 上限或陷入多轮返工死循环；
3. **跨章节/表注/勘误/表格算术矛盾漏检**（摘要与正文数值冲突、漏引表注口径、漏看勘误影响范围、表格 P/R/F1 矛盾、遗失公式被硬编）；
4. **引文段号漂移、上标/符号差异（`cm^2` vs `cm²`）、模糊匹配跨行串表或数字截断**（把 `150 µL` 截成 `50 µL`）；
5. **心算衍生数值/方向极性出错**（如 `IC50`/`EC10`/耗时越小越优被说反），或把作者推测、引述前人结果混作本论文实测、用未检索的“未报告”遮盖正文已有事实；
6. **后期修改误损草稿覆盖前序干净结果**，或因重复嵌套/单行压缩导致 `result.json` 可读性与可核验性下降。

## 2. 好作品：`literature-qa v5.0.2` 六大精简高纯机制

纯 Python 3.9+ 标准库实现（零外部运行时依赖，双核心脚本 `scripts/litqa.py` + `scripts/guardrails.py`）：

1. **超精简零截断指令 + 自适应短/长文节奏（`PACE`）**：`SKILL.md` 严格控制在 `<= 7.0 KB` UTF-8（零截断，保留完整方向/极性/表注作用域守卫、中文归因规范与异常处理表）；挂载无关 `/skills/*/scripts/litqa.py`；`prep` 内联输出 `TASK_MD`、5 雷达摘要、`CHUNKS (N)` 与自适应 `PACE`（短论文 `<=4` 块目标 `12–16` 轮，长论文 `>4` 块目标 `16–24` 轮，统一每轮单题直写防偷懒甩锅），校验 `manifest` 缺段（`input_gap`）并记录输入文件 `sha256_16` 哈希；`read 1..N` 严控 `< 7.4 KB` 并生成不可伪造的 `read_log.json` 覆盖账本，在 `t >= 420s` 尚无草稿时硬拦截继续泛读。
2. **5 高信噪比雷达开局预扫描（`scan.json`）**：精简移除低信噪比噪声告警，聚焦 5 类真正改变科学结论的高价值雷达——`TABLE_NOTE_LINKS`（表↔表注双向配对）、`ERRATA`（勘误）、`LIMITATIONS`（局限边界）、`ORPHAN_NUMBERS`（摘要/结论孤立数值冲突）、`TABLE_SANITY`（表格 P/R/F1 调和均值校验）以及 `LOST_EQUATION`（缺失公式 `material_limit` 防编造提示）。
3. **零仪式内联算术验算 + 方向极性守卫**：在 `SKILL.md` 中引导模型直接于扫查步内用单行 `python3 -c '...'` 复核衍生百分比、比值、F1 与矛盾算术（零额外轮次、不引入冗余外围字段），并将算式透明写入 `reader_inference` 论断；对 `IC50`/`IC10`/`EC50`/`LC50`/误差/耗时类指标强制校验“越小越优”方向与全单元格不等式。
4. **统一单题直写合验 + 按题命名增量补丁**：短长论文统一坚持每步单题 heredoc + `final`（`PROGRESS k/N` 增量反馈、禁止合写偷懒或正文甩锅“见 conditions”，绝不撞 16k 墙）；缺失类论断亦强制绑定 Methods/Limitations 范围原句以消除 `empty_ev=0` 缺证风险；`grep` 兼容 `-i`/`-E`/`-F` 等 POSIX 常用标志避免重试浪费；必要时通过按题命名的 `patch_<qid>.json` 局部修复。
5. **行隔离 + 结构引用感知的无损引文对齐 + 严格 `QUOTE` 守卫**：
   - `L1_exact` + 索引映射 `L2_norm` 自动对齐上标/LaTeX 符号（`cm^2`→`cm²`、`10^-3`→`10⁻³`）并切回原文逐字子串；将多片段省略短引 `"frag1 ... frag2"`（`L4_elided`）自动展开为纯连续原文短引（`L1_elided_part`），过滤 Markdown 表格分隔符 `--- | ---`；
   - 升级行隔离 `L5_fuzzy` 模糊回贴：单行引文绝不跨 `\n` 串入相邻表行，同时屏蔽文内文献号/公式编号（`[12]`、`Eq. (2)`、`Table 1`）后再校验全部测量数值（表格行严格要求测量数多重集完全相等），兼顾零误杀与零串行；配合双侧数字边界守卫（拦截 `50` 伪匹配 `150`）和默认严格 `QUOTE` 阻塞 + 1 行原文定位提示（保留 `--auto-quote` 可选开关）。
6. **去重洁净多行 JSON + 零误报认识论后审 + 单调原子检查点**：
   - 移除顶层 `claims` 中对完整 `evidence[]` 的二次重复拷贝（完整逐字证据清晰保留在 `answers[].claims[].evidence[]`，顶层 `claims` 保留轻量 `source_id`/`location[]` 索引），并彻底移除单行 JSON 压缩器，始终稳定输出易于人工与自动审阅的多行 `indent=1` 洁净 `result.json`；
   - 内置递归占位符硬拦截（`PLACEHOLDER`，豁免原文 `quote`）、第三人称引述归属提示（`ATTRIBUTION`，对表格行/表注/对照组零误报）与未检索缺口提示（`ABSENCE_UNSEARCHED`）；单调最佳检查点守卫保护已通过的 `/app/output/result.json`；完整原子交付 6 件套并在 `DONE` 输出简洁核验回执后直接交付结构化中文回答。

## 3. 好效果与可复核验证边界

- **109 项确定性单元与端到端回归（`tests/verify_skill.py`）**：覆盖 `SKILL.md <= 7.0 KB`、全格式输入、5 雷达与 `LOST_EQUATION`、自适应 `PACE`、上标/LaTeX 原文回切、`L4_elided` 展开为纯连续原文短引、屏蔽表格分隔符引文、行隔离与结构引用感知的模糊回贴（放行 `[12]`/`Eq.(2)` 省略并拦截跨表行串数）、硬阻塞 `QUOTE`+原文提示与可选 `--auto-quote`、按题命名 `patch_<qid>.json`、`PLACEHOLDER`/零误报 `ATTRIBUTION`/`ABSENCE_UNSEARCHED`、420s `[PACE]` 门控、单调检查点保护、`sha256_16` 溯源、超 90 KB 仍保持洁净多行 `indent=1` JSON、动态契约适配以及全仓库文档版本一致性自动审计，109/109 全部通过。
- **14 组确定性对抗消融（`benchmarks/run_ablation.py`）**：覆盖 14 类高频合成故障注入，14/14 精准拦截或无损自愈；另提供 `references/gain_verification.md` 与正式 JSON Schema `references/output-schema.json`。
- **诚实边界**：本地示例与合成消融仅验证确定性护栏与接口正确性，不替代平台隐藏正式案例的 Harbor 自动评测得分。

## 4. 公开仓库链接

- GitHub（匿名可访问）：`https://github.com/yourhoneypomelo-cell/literature-qa-skill`（同时按两行格式登记于根目录 `GITHUB_URL.txt`）。
