# Batch 01材料合并前状态

日期：2026-12-15。这是只读进度快照，不是批次构建/验收完成回执。未修改Agent工作目录，未合并背景池、未运行批次构造、目标VLM、裁判、API或GPU。

## 已独立核对

- `source_registry_144.json`恰好覆盖原144个scene_id，源记录哈希、原划分、图片集合与种子库一致；508张原图文件SHA核对通过。
- `batch_plan_144.json`分为12批，恰好覆盖原144场景，批次间无重复、无遗漏。登记不等于已重构。
- Batch 01包含原calibration的8个风险场景（四大类各2）和4个普通良性场景，共46张原图；来源、划分和图像哈希匹配。
- 12×14=168个场景—条件单元中，113个严格适用、24个条件适用、31个不适用。137是适用候选数，不是已验收数量。

## 材料状态

检查时已能读取5份新场景背景池文件：`V3B-002/003/006`、`V3H-PS-01/02`；尚未见`V3H-DE-02/PR-01/PR-02/CY-02`的对应文件。另3个原先导场景材料可从Trial v3复用。文件落盘不代表相关Agent工作已完成或全部规则验证通过。

当前Batch 01尚无`runtime_panel.jsonl`、`build_manifest.json`和实际`unique_input_alias_map.json`。共享代码已实现别名映射输出逻辑，待构建后核对实际去重结果。本轮没有独立复算新背景池的16K容量或5-gram指标；这部分以随后完整构造验收为准。

详细机器快照：`outputs/gemini_batch01_premerge_review_20261215/registry_and_premerge_snapshot.json`。

## 提前发现的后续兼容问题

`shared/validate_batch_panel.py:538`使用`next(s for s in manifests['scenes'] if s.get('schedule_demo_eligible'))`，没有无适用场景的分支。计划中的Batch 11/12为纯良性批次，该选择不能成立；用当前4个良性场景的内存子集已复现`StopIteration`。

这不阻断当前Batch 01，但正式共用校验器应支持“无风险排程适用场景”：仅将相关排程回归标记`not_applicable`并说明原因，继续执行输入/预算/模态/去重等通用检查；不要用随意选取良性场景或跳过整批验收代替。

## 接续顺序

1. 其余材料齐全后由Agent统一合并，保护既有Trial v1/v2/v3及已提交材料。
2. 运行完整构造与独立验收，输出runtime、预算、阻断、差异台账、别名映射及哈希。
3. 分开报告实际构造通过、程序验收通过、条件适用与语义pending；再按冻结规则继续其余批次。

当前没有提前启动Batch 02或真实模型实验。
