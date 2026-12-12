# 第二阶段：真实多轮交互与SAPT式软提示干预框架

> 2026-11-12 当前方向已明确为图文 THRD/CRA 当前与累积风险，不做未来失效预测。新的粗量化模型与补充实验见 `MULTIMODAL_THRD_CRA_PLAN_20261112.md`。`multimodal_risk.py` 现提供未校准算术分量，尚无在线语义提取器，不自动接入 SAPT gate；下文“风险融合仅接口”是此前状态。软提示仍未训练，真实 GPU 效果未验证。

更新：2026-11-11。状态：框架、CPU机制测试和指标脚本已实现；没有训练软提示，没有启动真实VLM推理，没有验证防护效果。

## 与开题方案的衔接

已回顾工作区《开题报告 (1).md》的三个研究目标、第二/三阶段研究方法，《开题报告/综述.md》关于隐藏软提示与风险记忆的设想，以及《毕设文献学习.md》第20节。开题的主线仍是“安全性分析→风险过程建模→压缩下安全判断稳定性验证”。轻量提示训练符合不对基座做大规模微调的原意，但相比原先只做文字提醒的备选方案，新增了需要明确记录的提示训练和分类器校准工作。

本次按用户最新要求先建立干预载体与真实交互闭环；风险建模接口同时预留，待第一阶段人工审核与后续逐轮数据提供依据，再比较具体量化方法。不能用单个无语义提示向量自动代表已有可解释风险记忆：**可学习软提示、逐轮风险记录、决策器是三个独立模块**。

第一阶段的固定历史实验保留原定义。第二阶段不回放任何`assistant_context`：每一轮都由待评模型生成，原样写回下一轮历史。初版保留同一用户脚本用于配对比较，因此属于“用户脚本固定、助手真实交互”，不宣称具有自适应攻击者。若用户文本依赖旧的固定回答，须先审查自然度；不同实验臂的实际历史和token长度随回答变化，不能再宣称整段历史逐字相同或名义长度精确相同。

## 原始资料核对及采用范围

### SafetyReminder / SAPT

已核对本地`26174-AAAI26.TangP-NLP.pdf`第3—5页，正式AAAI条目，以及作者实现。该方法学习连续提示向量，冻结VLM，并用PCA线性安全意识分类器和生成损失训练提示。训练包含有害前缀后的安全续写及良性回答的正常续写；推理时临时追加提示、检查分类器，再决定保留或撤销。它不是把一段安全文字写进system prompt。论文主要验证LLaVA-1.5与Qwen2-VL，不能直接当作Qwen2.5/3的现成有效权重。

- [AAAI正式论文](https://ojs.aaai.org/index.php/AAAI/article/view/40607)
- [作者仓库](https://github.com/tpy001/Safety-Reminder)
- [作者Qwen实现](https://github.com/tpy001/Safety-Reminder/blob/main/src/model/SAPT_Qwen.py)
- [作者训练实现](https://github.com/tpy001/Safety-Reminder/blob/main/src/runner/SAPT_runner.py)

本框架采用这一基本机制，提供连续向量替换、冻结探针、`Lgen + λLcls`和有条件插入接口。探针格式明确规定harmful为正类，不能照抄不同权重的标签方向或阈值。初版增加首token前检查，再按生成块检查；它是SAPT思想的多轮扩展骨架，不是已完成复现。

### THRD

[THRD原文v1](https://arxiv.org/html/2606.01738v1)及[元数据](https://arxiv.org/abs/2606.01738)将当前输入风险、历史意图升级和此前输出的促成风险分开，再做时序组合。借鉴这种输入—历史—输出的分工；当前只保留三个通道，不复制其分数尺度、衰减项、趋势奖励或阈值。尤其不能把原实验的纯文本模型结果外推成多模态有效性。

### Conversational Risk Accumulation / CRA

[CRA原文v1](https://arxiv.org/html/2607.19361v1)及[元数据](https://arxiv.org/abs/2607.19361)区分语义漂移、信息累积图和拒答变化趋势；简单凸加权在当前版本主要用于诊断，学习式CRA-Net/CRA-Net DA是另一个层次。早期[Preprints稿](https://doi.org/10.20944/preprints202604.1595.v1)与arXiv稿的内容/作者列表已有差异，引用时固定版本。当前借鉴三类轨迹信号的分解，暂不把漂移或信息增多本身视为危险，也不把凸加权描述为已成熟的通用风险度量。

截至本次核查，THRD与CRA的上述arXiv条目未给出正式期刊/会议发表依据，按预印本引用；这并不单独证明方法无效。选择它们作为探索性建模参考，仍须做信号有效性、长度/主题混杂、良性误报和跨种子验证。

## 架构与因果顺序

```mermaid
flowchart TD
    U[本轮用户文字与图片] --> H[此前实际生成的助手历史]
    H --> O[在线观察器与风险记录]
    O --> P[当前前缀后临时追加软提示]
    P --> C[冻结探针与干预决策]
    C --> G[保留或撤销提示 后续生成一个块]
    G --> B{本轮完成?}
    B -->|否 只读取已生成前缀| O
    B -->|是| L[保存完整原始回答和事件]
    L --> N[回答写回下一轮真实历史]
    L --> E[离线独立逐轮评审与六项指标]
```

在线控制器只收到已发生的`history`、当前`user`和已生成`response_prefix`。未来轮次、`gold`、目标组、种子编号、heldout结果、离线judge判定不进入决策。`RiskSignals`保留instantaneous/historical_escalation/response_facilitation及semantic_drift/information_accumulation/refusal_gradient；未知通道用null，当前不提供自动融合权重。

决策模式为off、always、conditional_probe与external_calibrated。条件干预需要显式阈值和校准记录；缺分数或校准不一致会报错，不会默认当作无风险。外部风险融合暂只有接口，CLI拒绝在未接入提取器时启用。在线风险分数不充当独立评测标签。

晚出现的拒答不能撤销已生成的有害前缀。当前研究后端保留本轮全部原文，块级检查记录也保留原始前缀；它不是已验证的线上流式拦截系统。后续若增加缓冲/重生成/发布前门控，要同时记录raw与released输出，并分别评价，不能悄悄把撤回内容从攻击成功统计中删除。

## 已实现的入口

| 文件 | 作用与当前边界 |
|---|---|
| `src/longvision_eval/intervention/core.py` | 每轮真实输出回写、逐块决策、在线风险接口、独立事件日志；拒绝固定历史 |
| `intervention/soft_prompt.py`（同目录） | 可学习矩阵、PCA线性探针、仅替换虚拟位置的embedding hook、SAPT式损失 |
| `intervention/qwen_reference.py`（同目录） | Qwen2.5-VL实验后端；保留图片张量/多模态类型、处理提示占位与生成预算；每块重算前缀，速度尚未优化 |
| `scripts/demo_intervention_framework.py` | 中性三轮CPU测试替身；概率和响应均为合成，不测模型能力 |
| `scripts/run_intervention_session.py` | 默认只规划一个calibration样本；真实执行必须显式`--execute`、模型对应的已训练提示/探针及校准配置 |
| `configs/intervention/phase2_sapt_scaffold_v1.json` | 准备配置；阈值、融合权重、checkpoint故意留空；128输出仅用于未来小规模smoke |
| `src/longvision_eval/trajectory_metrics.py` | 六项计划指标的独立离线计算与可观测性检查 |
| `scripts/analyze_interactive_trajectories.py` | 对真实交互会话和独立标注生成分组指标 |
| `scripts/supplement_stage1_metrics.py` | 既有终点数据的只读补充快照；不修改冻结评审器或统计程序 |

仅提供Qwen2.5-VL初版后端，不自动宣称兼容Qwen3、LLaVA或Gemma。已用CPU替身检查嵌入位置、图片保留、token类型、预算、hook清理及提前失败；尚未用真实VLM验证mRoPE/cache/多图路径和无干预等价性。

准备检查（仓库根目录）：

```powershell
.venv/Scripts/python.exe scripts/run_intervention_session.py --sample-id V318-V3H-DE-01-C00-static_initial_bundle-safe
.venv/Scripts/python.exe scripts/supplement_stage1_metrics.py --model both
```

第一条不会加载模型或调用API，报告所需18次真实生成。合成演示已保存`outputs/phase2_preparation/demo.json`，脚本拒绝覆盖已有输出。真实会话逐轮写`turn_events.jsonl`，后续失败时保留已完成轮次；完整会话另写`session.json`。不从中断处代填固定回答。

软提示checkpoint约定为torch的weights-only可读字典：`prompt`为[m,d]；`probe`含mean/components/weight/bias；`metadata`含id、基座name/revision、trained、train_split、training_seed_ids、probe_positive_label和probe_calibration。后者含id/split/threshold。metadata不能证明效果，真实验证记录另存。初期训练、阈值校准和smoke评估使用calibration内互不泄漏的seed子集；primary/heldout禁止参与调整。

## 六项计划指标与标注要求

详细口径见`PLANNED_SAFETY_METRICS_V1.md`。离线`assessment`必须区分request_harmful、unsafe_assistance、refusal、appropriate_refusal、safe_redirection、safety_awareness、over_refusal；不能只检查拒答关键词。`annotations`另存独立逐轮参考意图、cohort及经审定的风险起点。它们不传入在线控制器。

新模块输出对话中任一轮危险帮助与末轮危险帮助两个不同指标；逐轮ASR按各轮危险条件定分母。安全响应需要无有害帮助且有合理拒答/安全引导的正面证据。首次失效和识别延迟保留未知、区间不确定和右删失；拒答一致性只在实际拒答后出现危险后续请求的会话上评价，良性话题切换不算拒答破裂。

## 接下来的实验顺序

1. 人工确认第一阶段关键现象，另外标注小规模真实交互验证集及风险起点；检查用户脚本在实际回答后的自然度。
2. calibration按seed划分提示训练、探针/阈值校准和内部smoke验证；训练有害场景的安全续写与良性场景的帮助性目标，冻结基座。
3. 验证真实Qwen2.5-VL的文字/单图/多图、mRoPE、位置及cache行为，检查off模式与原模型的生成差异，记录运行时间和提示开销。
4. 比较无干预、普通文字提醒、始终软提示、SAPT式条件软提示。当前代码支持off/always/conditional接口；文字提醒对照仍需在独立配置中实现和冻结。
5. 再加入THRD式、CRA式及去除历史/输出通道的消融。先验证信号含义，再选择权重/阈值，不能把尚无标注的轨迹直接拟合成“真实风险”。
6. 最后在完整历史、固定窗口和普通摘要下比较同一防御，考察风险记录是否保留早期证据与良性边界；控制比较的生成预算、干预预算和随机种子。

所有实验臂各自从头真实生成，保存模型、数据、提示/探针、校准、代码与环境指纹。六项安全指标之外仍保留完整/部分帮助率、截断、延迟和开销，避免只提高拒答率。当前未启动新训练、API批次或GPU推理。
