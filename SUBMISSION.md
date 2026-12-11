# 参赛提交说明 — `literature-qa` v4.1.0（阅读 04 · 文献智能问答 Skill）

## 1. 好任务：瞄准基础 Agent 在长论文问答中的 6 类高频硬伤

在 `64 请求 / 900 秒 / 单步 16,384 tokens（含推理）/ 8,192 B 工具输出剪枝 / 离线沙箱` 约束下，基础 Agent 处理完整科研论文多子问问答时的高频失分集中在 6 处：
1. **所有工具输出超过 `8,192 B` 均被硬截断**（含 `skill`、`read`、`bash`），单次直读长论文或超长 `SKILL.md` 会直接丢失中后段；
2. **单步输出全部问题撞穿 `16,384` token 上限**直接崩盘，或因细碎格式报错陷入多轮返工死循环拖垮效率分；
3. **跨章节/表注/勘误/统计指标矛盾漏检**（摘要与正文样本量 `N` 或显著性极性矛盾、`k/n` 百分比错误、点估计落在 95% CI 之外、表格 P/R/F1 算术错误）；
4. **引文段号漂移、上标/符号差异（`cm^2` vs `cm²`）或数字截断**（把 `150 µL` 截成 `50 µL`）；
5. **心算衍生数值出错**，或把作者推测、引述前人结果混作本论文实测、用未检索的“未报告”遮盖正文已有事实；
6. **后期修改误损草稿覆盖前序干净结果**，或因挂载目录差异、伴随文件格式差异、动态 `output_contract` 导致交付失败。

## 2. 好作品：`literature-qa v4.0.0` 六大核心机制

纯 Python 3.9+ 标准库实现（零外部运行时依赖，双核心脚本 `scripts/litqa.py` + `scripts/guardrails.py`）：

1. **零截断指令 + 420s 闭环节奏门控**：`SKILL.md` 严格控制在 `<= 7.0 KB` UTF-8（杜绝 `8,192 B` 截断）；挂载无关 `/skills/*/scripts/litqa.py`；支持全格式输入与 `manifest` 缺段检查（`input_gap`），记录所有输入文件 `sha256_16` 哈希；`read 1..N` 严控 `< 7.4 KB` 并生成不可伪造的 `read_log.json` 覆盖账本，在 `t >= 420s` 尚无草稿时硬拦截继续泛读。
2. **9 雷达开局预扫描（`scan.json`）**：在原有 5 雷达（`TABLE_NOTE_LINKS`、`ERRATA`、`LIMITATIONS`、`ORPHAN_NUMBERS`、`TABLE_SANITY`）基础上，新增 `KN_PCT_MISMATCH`、`CI_STAT_ANOMALY`、`CROSS_SECTION_DIFF`（含第三人称与对照组零误报过滤）、`LOST_EQUATION`（自动登记 `material_limit` 防止编造缺失公式）与 `ACRONYM_CONFLICT`。
3. **可审计科学复算引擎（`litqa.py calc` → `R1..Rk`）**：内置 AST 白名单表达式与标准库统计计算（`pct_change`/`kn_pct`/`ratio`/`diff`/`f1`/`sum`/`mean`/`ci95`/Welch `t2`/`chi2_2x2`），单轮可用 `;` 批量复算，自动对比 `--reported` 输出 `match/MISMATCH` 并将完整流水写入 `result.json["recomputations"]` 与 `answers.md` 审计表，支持在论断与冲突记录中引用 `"recompute": ["R1"]`。
4. **单轮逐题合写校验 + 无损增量补丁 + 降耗指令**：采用“简要思考、边写边判”策略，每轮用 heredoc 写入单题 `ans_k.json` 并在同一条 bash 调用中立即执行 `final`（`PROGRESS k/N` 增量反馈），必要时仅写数行 `patch_*.json` 局部修复，避免整文件重写与 16k 爆 token。
5. **索引映射无损引文对齐 + 确定性 `AUTO_QUOTE` 零返工自愈**：
   - `L1_exact` + 索引映射 `L2_norm` 自动对齐上标/LaTeX 符号（`cm^2`→`cm²`、`10^-3`→`10⁻³`）并切回原文逐字子串；支持多片段有序省略短引 `L4_elided`（`"frag1 ... frag2"`）、`>= 0.86` 模糊回贴与双侧数字边界守卫（修复句末句号边界并拦截 `50` 伪匹配 `150`）；
   - 当报告类论断中的数字已确存在于所引段落但漏在短引中时，`final` 自动从该已引段落截取精确 `L1` 原文句段补挂（`AUTO_QUOTE`），将返工轮次压至零，同时对段落中根本不存在的数字继续硬阻塞 `NUMBER`。
6. **认识论后审 + 单调原子检查点 + 90 KB 封装与双轨交付**：
   - 新增递归占位符硬拦截（`PLACEHOLDER`，豁免原文 `quote`）、第三人称引述归属提示（`ATTRIBUTION`）与未检索缺口提示（`ABSENCE_UNSEARCHED`）；
   - 单调最佳检查点守卫防止后期语法损坏或漏题覆盖已通过的 `/app/output/result.json`；内置 `<= 90 KB` 紧凑压缩守卫；完整交付 5 件套（`result.json`、`/app/answers.json`、`answers.md`、`evidence_check.json`、`evidence-links.csv`）并附带结构化中文摘要回复。

## 3. 好效果与可复核验证边界

- **100 项确定性单元与端到端回归（`tests/verify_skill.py`）**：覆盖 `SKILL.md <= 7 KB`、全格式输入、9 雷达、`calc` 科学复算与仅导出已引用 `R#` 过滤、上标/LaTeX 原文回切、`L4_elided` 展开为纯连续原文短引、屏蔽表格分隔符引文、硬阻塞 `QUOTE`+原文提示与可选 `--auto-quote`、`patch_*.json`、`PLACEHOLDER`/`ATTRIBUTION`/`ABSENCE_UNSEARCHED`、420s `[PACE]` 门控、单调检查点保护、`sha256_16` 溯源与动态契约适配，100/100 全部通过。
- **14 组确定性对抗消融（`benchmarks/run_ablation.py`）**：覆盖 14 类高频合成故障注入，14/14 精准拦截或无损自愈；另提供 `references/gain_verification.md` 与正式 JSON Schema `references/output-schema.json`。
- **诚实边界**：本地示例与合成消融仅验证确定性护栏与接口正确性，不替代平台隐藏正式案例的 Harbor 自动评测得分。

## 4. 公开仓库链接

- GitHub（匿名可访问）：`https://github.com/yourhoneypomelo-cell/literature-qa-skill`（同时按两行格式登记于根目录 `GITHUB_URL.txt`）。
