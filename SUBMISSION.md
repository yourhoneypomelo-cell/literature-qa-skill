# 参赛提交说明 — `literature-qa` v5.1.2（阅读 04 · 文献智能问答 Skill）

## 1. 好任务：瞄准基础 Agent 在论文问答中的 6 类高频硬伤

在 `64 请求 / 900 秒 / 单步 16,384 tokens（含推理）/ 8,192 B 工具输出剪枝 / 离线沙箱` 约束下，基础 Agent 处理科研论文多子问问答时的高频失分集中在 6 处：
1. **所有工具输出超过 `8,192 B` 均被硬截断**（含 `skill`、`read`、`bash`），单次直读长论文或超长 `SKILL.md` 会直接丢失中后段；若 `prep` 未输出 `case.json["task_instruction"]`，还会漏看案例级特殊要求；
2. **节奏失衡与 16k 崩溃**：短论文上多余的探索/工具仪式拖慢效率分，长论文上单步全写或并行输出多题撞穿 `16,384` token 上限；
3. **跨章节/表注/勘误/阴性对照/统计分组/区间与自由度矛盾漏检**（摘要与正文数值冲突、漏引表注口径、漏看勘误与阴性对照/数据省略理由、表格统计字母两两对比漏读、P/R/F1 矛盾、遗失公式被硬编）；
4. **引文段号漂移、跨题隔离漏引、上标/符号差异（`cm^2` vs `cm²`）、模糊匹配跨行串表或数字截断**（把 `150 µL` 截成 `50 µL`）；
5. **心算衍生数值/方向极性出错**（如“从 1.2 上升到 0.8”或 `IC50`/`EC10`/耗时越小越优被说反、跨量级单位换算差 $10^3\times$），或把作者推测、引述前人结果混作本论文实测、用未同步到 `unanswered_parts[]` 的“未报告”遗漏必答缺口；
6. **后期修改误损草稿覆盖前序干净结果**，或因单行压缩、描述性契约误复制键导致 `result.json` 可读性与可核验性下降，以及伴生报告 `answers.md`/`evidence-links.csv` 审计信息不全。

## 2. 好作品：`literature-qa v5.1.2` 六大精简高纯机制

纯 Python 3.9+ 标准库实现（零外部运行时依赖，双核心脚本 `scripts/litqa.py` + `scripts/guardrails.py`）：

1. **超精简零截断指令 + 自适应节奏（`PACE`）+ 完整任务透传**：`SKILL.md` 严格控制在 `<= 7.0 KB` UTF-8（零截断）；挂载无关 `/skills/*/scripts/litqa.py`；`prep` 完整透传 `case.json["task_instruction"]`（`CASE_INSTRUCTION`）与 `TASK_MD`，采用中段裁剪（先裁 `SECTION MAP` 绝不裁雷达与 `CHUNKS`/`PACE`），校验 `manifest` 缺段（`input_gap`）并记录 `sha256_16` 哈希；`read 1..N` 严控 `<= 7.4 KB` 并生成不可伪造的 `read_log.json` 覆盖账本，在 `t >= 420s` 尚无草稿时硬拦截继续泛读。
2. **5 核心 + 3 静默触发高信噪比雷达（`scan.json`）**：在保留 5 类核心雷达（`TABLE_NOTE_LINKS`、`ERRATA`、`LIMITATIONS`、`ORPHAN_NUMBERS`、`TABLE_SANITY` + `LOST_EQUATION`）基础上，新增 3 个**无命中即零字节静默**的精准雷达——`NEG_CONTROL/OMISSION_RATIONALE`（阴性对照/未检出/省略理由段落）、`STAT_GROUPS/UNIT_SCALES`（表格统计分组字母与跨量级 SI 单位组合）、`BOUNDS_AND_DF`（倒置置信区间与 `F(df1,df2)` 超过总样本量 `N`），零噪声提示高风险点。
3. **零仪式内联算术 + 确定性方向极性与行内算式守卫**：引导模型在扫查步内用单行 `python3 -c '...'` 验算（零额外轮次），并由 `final` 确定性拦截严格单调同单位方向反转（`POLARITY`，避开 `improved`/`提升`/`提高` 等多义词）及 `reader_inference` 行内等式误算（`MATH`，兼容链式等号、科学计数法 `x` 与百分比量纲校验，跳过论文/作者原错引述，低误报）；同时对 `IC50`/`IC10`/`EC50`/`LC50`/误差/耗时类指标强制校验“越小越优”与全单元格不等式。
4. **单题直写即时合验 + 跨题自洽与缺口同步守卫**：每轮单题写入 `ans_k.json` 后立即运行 `final`（`PROGRESS k/N` 逐题即时消错，绝不攒到最后引发集中大返工，严禁并行写多题防 16k 崩溃）；新增 `CITE_PARITY`（拦截正文/`conditions` 已引用 `P#` 却漏挂本题 `claims[].evidence[]`，自动排除 ML 指标 `F1`、`Degussa P25`/`P25 (TiO2)`、中英文范围 `P1 至 P7` 及否定语境）、`UNANSWERED_SYNC`（拦截 `partial` 题将 `not_reported` 漏记入 `unanswered_parts[]`）、支持字典与字符串双格式并报告语法错误的 `source_groups.json`，以及增强版 `patch_<qid>.json`（支持 `claims` 键并对未知键/未命中 ID 报错而非静默丢弃）。
5. **精简逐字引文 + 行隔离无损对齐 + 严格 `QUOTE` 守卫**：
   - `SKILL.md` 强制提供覆盖该论断全部报告数值的精简原文短引或精确表行（避免整段粘贴）；`L1_exact` + 索引映射 `L2_norm` 自动对齐上标/LaTeX（`cm^2`→`cm²`、`10^-3`→`10⁻³`）并回切原文；`L4_elided` 展开为纯连续原文短引（`L1_elided_part`），过滤 `--- | ---`；
   - 行隔离 `L5_fuzzy` 绝不跨 `\n` 串表，屏蔽 `[12]`/`Eq. (2)` 后严检测量数值；双侧数字边界守卫拦截 `50` 伪匹配 `150`；默认严格 `QUOTE` 阻塞 + 1 行原文定位提示（保留可选 `--auto-quote`）。
6. **洁净多行 5 件套原子交付 + 零误报后审 + 单调最佳检查点**：
   - 修复描述性 `output_contract` 误克隆单数 `top.claim` 的 3 倍冗余问题，去重 `flat_claims[].location[]`，在 `answers[].claims[]` 与顶层 `claims[]` 中均保留经逐字核验的 `evidence[]`，始终输出洁净多行 `indent=1` `result.json`；
   - 原子交付 **5 件套**：`/app/output/result.json`、`/app/answers.json`、`/app/output/answers.md`（含缩进引文、冲突双方完整原文、已读/未读章节与原因、`material_warnings`、`status_note` 及核验摘要表）、`/app/output/evidence_check.json`（含自识别元数据）与 `/app/output/evidence-links.csv`（状态与和解后的 `result.json` 严格同步）；独立复验统一通过 `python3 /skills/*/scripts/litqa.py check`（支持枚举与冲突双侧引文校验，不在输出目录残留脚本）。

## 3. 适用边界与诚实限制

- **机制边界**：确定性脚本保证原文逐字定位、双侧数字边界、行隔离模糊回贴、同单位方向极性与显式行内算式一致、子问覆盖、正则缺口复跑、占位符拦截及 8 雷达预筛；语义蕴含、复杂因果推断与跨段科学综合仍依赖 `SKILL.md` 规范与模型判断。
- **能力范围**：`TABLE_SANITY` 针对 Precision/Recall/F1 调和均值；`BOUNDS_AND_DF` 针对倒置数值区间与 `F(df1,df2)` 超 `N` 矛盾；`ORPHAN_NUMBERS` 提示摘要/结论与正文差异供模型复核而不强行改写正文；不执行图片像素级 OCR 或联网检索。
- **验证口径**：本地合成示例（`examples/minimal/`）与 18 项合成对抗消融（`benchmarks/run_ablation.py`）仅验证接口契约与确定性护栏；正式竞赛得分以平台隐藏 Harbor 测试集为准，且不把任何自动执行步数/耗时指标宣称为人工核对时间。

## 4. 可复核测试证据与公开仓库

- **131 项确定性单元、Schema 与端到端回归（`tests/verify_skill.py`）**：覆盖 `SKILL.md <= 7.0 KB`、全格式输入与 `CASE_INSTRUCTION` 透传、5+3 雷达（含多列相邻管道表统计字母分组）与 `LOST_EQUATION`、自适应 `PACE`、上标/LaTeX 回切、行隔离模糊回贴、`POLARITY`/`MATH`（含 `improved`/`提高`、链式等号、科学计数法与百分比量纲低误报校验）、`CITE_PARITY`（含 ML `F1` / `P25 TiO2` / 中文范围零误报）/`UNANSWERED_SYNC`/`QUOTE`/`PLACEHOLDER`/`ATTRIBUTION`、`source_groups.json` 字典与字符串双格式及损坏报错、增强 `patch_<qid>.json`、`additionalProperties:false` 下 `answers.md` 零崩溃、`evidence-links.csv` 状态同步、损坏/畸形 JSON 下 `check` 优雅报错、JSON Schema `$defs` + 兄弟键/`minLength`/`minimum` 校验及全仓库版本与术语一致性审计，131/131 通过。
- **18 组确定性对抗消融（`benchmarks/run_ablation.py`）**：18 类合成故障注入 18/18 拦截或无损自愈（无 Skill 基线为 0/18 确定性拦截）。另附 `references/gain_verification.md` 与 Draft 2020-12 正式 `references/output-schema.json`。
- **公开 GitHub 仓库（匿名可访问）**：`https://github.com/yourhoneypomelo-cell/literature-qa-skill`（登记于根目录单行 `GITHUB_URL.txt`）。
