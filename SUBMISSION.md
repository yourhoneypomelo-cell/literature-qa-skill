# 参赛提交说明 — `literature-qa` v3.3.0（阅读 04 · 文献智能问答 Skill）

## 1. 好任务：瞄准基础 Agent 在真实长论文问答中的 6 类高频失分

在 `64 请求 / 900 秒 / 单步 16,384 tokens（含推理）/ 8 KB 工具输出剪枝 / 离线沙箱` 约束下，基础 Agent 面对带段落编号的完整科研论文（常含数十段落、复杂表格与多子问中文问题）时，高频失分并不在语言流畅度，而在 6 类硬伤：
1. **单次读取超 8 KB 被工具剪枝截断**，导致中段方法、结果与表格漏读；
2. **单步输出全部问题触发 16,384 token 硬上限**，直接中止会话零产物；
3. **跨章节/表注/勘误割裂与内部矛盾漏检**（如摘要与主表数值不一致、Precision/Recall/F1 表格算术矛盾、错误题干前提未识破）；
4. **引文段号漂移、标点改写或数字截断**（例如把 `150 µL` 误截为 `50 µL`）；
5. **把作者推测、引述前人数据或模型自算混作“本论文实测”**，或用“原文未提及”掩盖其实存在于正文的证据；
6. **忽视中文表达与结构编号差异**（如 `表 2`、`第 3.2 节`、`"下降 22.2%"`）造成校验误报，或因挂载目录差异（`/skills/literature-qa` vs `/skills/weekly-skill`）及额外伴随输入文件导致工具失效。

## 2. 好作品：`literature-qa v3.3.0` 核心机制与改进

本作品以纯 Python 3.9+ 标准库实现（零外部运行时依赖，双脚本 `scripts/litqa.py` + `scripts/guardrails.py`），形成面向受限评测沙箱的五步确定性闭环：

1. **零截断指令 + 挂载无关与全格式输入容错**：`SKILL.md` 严控在 `<= 7.0 KB` UTF-8 字节内（彻底杜绝 `8,192 B` 工具输出剪枝截断指令）；采用 `python3 /skills/*/scripts/litqa.py` 兼容 `/skills/literature-qa` 与 `/skills/weekly-skill`；`prep` 统一解析 `/input/case.json` 及引用/伴随文件（JSON/JSONL/MD/TXT/CSV/TSV/XML/HTML/TeX/DOCX/静默 PDF），校验 `paragraph_manifest` 缺段（`input_gap`），并在第 1 步立刻落盘合法的早起保底骨架 `/app/output/result.json`（含 `.checkpoint_sha` 防误判）。
2. **UTF-8 字节级永不剪枝的顺序全读 + 真实 `coverage` 账本**：`prep` 摘要严格 `< 6 KB`，`read 1..N` 每块按字符与 UTF-8 字节双重封顶（`<= 6,800 B`，且严格单步读取禁止 `;` 串联），中英文均永不触发 8 KB 截断，且每一条 `read`/`show`/`grep` 真实写入 `read_log.json`，最终自动生成不可伪造的章节与段落覆盖报告。
3. **五雷达高风险自动扫描**：`prep` 开局自动检测——① 摘要/结论“孤儿数字”（未出现在正文的冲突候选）；② 表格 `Precision/Recall/F1` 调和平均算术一致性（`TABLE_SANITY`）；③ 按表号严格隔离的双向 `Table ↔ Footnote` 链接（过滤正文误联）；④ `ERRATA` 显式勘误（排除语料清洗套话误报）；⑤ `LIMITATIONS/UNMEASURED` 未测声明。
4. **防 16k 爆 token 的逐题分步原子论断 + 双模式引证**：强制每轮仅写 1 道题（`/app/work/litqa/ans_*.json`，原子化论断并直引原表、表注与方法段），单步 `< 3.5k` tokens；同时支持直接 `evidence` 原文短引与紧凑 `refs`（`P12:2` / `@group`）；子问按 `(a)(b)(c)` 字母逐一强制覆盖（屏蔽年份 `(2023)` 误切）；4 层 `basis`（`measured` 含显式未测声明 / `author_interpretation` / `cited_prior_work` / `reader_inference`）自动映射 `kind`（`reported` / `inferred`）。
5. **毫秒级 5 级无损原文回链修复 + 硬阻塞引文级数值核验 + 干净 5 件套交付**：
   - 将 `O(len)` 精确/归一化跨段查重与单段 L5 模糊对齐分离（60 KB 长论文 `final` 耗时 `< 0.2 s`）；双侧数字边界守卫拦截 `50 µL` 伪匹配 `150 µL`，自动修复错段号（`verbatim_id_repaired`）与轻度漂移（`repaired_to_source`，相似度 `>= 0.86` 且数字词元不变量保护）；
   - 低误报中英数值追踪自动屏蔽 `表/图/节/公式/第N`、化学式/合金代号、中文语篇量词与年份，完整支持 `8x`、`2.22x`、`32k`、句末整数及 `"下降 22.2%"` ↔ `"-22.2%"`；**并将引文级缺数（`QUOTE`）设为硬阻塞问题**，确保报告类论断中的每个关键数字都真实出现在所附英文短引文内；
   - 重跑每条 `not_reported[].searched` 正则生成真实 `search_hits[]`，仅对命中非局限性正文段落的伪缺口发出 `ABSENCE_HIT` 警告；
   - 自动适配动态 `output_contract`（含状态枚举映射与 `additionalProperties: false`），一次性原子交付干净无冗余脚本的 5 件套：**`/app/output/result.json`**、**`/app/answers.json`**、**`/app/output/answers.md`**、**`/app/output/evidence_check.json`**、**`/app/output/evidence-links.csv`**。

## 3. 好效果与证据边界

- **确定性单元测试与端到端回归**：`tests/verify_skill.py` 共 **76 项测试**覆盖 `SKILL.md <= 7 KB` 硬门禁、全格式输入、60 KB 长论文与中文分块 `< 7.6 KB` 字节护栏、60 KB 论文 5 模糊引文毫秒级完成、manifest 缺段、F1 算术矛盾、双侧数字边界、错段号/模糊引文修复、`8x/2.22x/句末整数` 数值匹配、硬阻塞 `QUOTE` 校验、局限性段 `ABSENCE_HIT` 防误报、动态契约适配与干净交付，全部通过。
- **10 组对抗消融验证（`benchmarks/run_ablation.py`）**：在合成对照输入上注入 10 类真实高频故障（漏题、漏子问、伪造引文、数字截断、错段号、引文漂移、数值篡改、伪未报告、F1 算术矛盾、manifest 缺段），实现 **10/10 精准拦截或无损修复**。
- **最小离线复现示例**：`examples/minimal/run_example.sh` 完整演示 `prep → read → grep → final --strict → check → verify_qa.py` 闭环（示例数据为自拟合成材料，明确区别于平台隐藏正式案例）。
- **诚实边界说明**：以上本地测试用于验证确定性护栏与接口健壮性，不替代平台隐藏三篇论文的正式 Harbor 同预算评测成绩；平台实际得分以官方自动评测为准。

## 4. 公开仓库链接

- GitHub（匿名可访问）：`https://github.com/yourhoneypomelo-cell/literature-qa-skill`（同时登记于根目录 `GITHUB_URL.txt`）。
