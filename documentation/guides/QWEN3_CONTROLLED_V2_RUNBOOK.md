# Qwen3 真实多轮完整因素面板 v2

> **2026-12-12更新：本方案已按用户要求搁置。** 以下部署、闸门及正式运行指令仅供备查，不自动执行。已有数据保留；当前进度和下一步以 `documentation/PROJECT_HANDOFF.md` 为准。

2026-12-12。新主干：`experiments/qwen3_controlled_v2/`。旧数据不覆盖；旧机器评审已暂停。

## 已完成与尚未执行

已生成5184条用户脚本，计划103680次目标模型调用；37条calibration闸门包含在正式面板中复用。已通过离线测试。当前工作环境没有云端SSH会话和新提供商凭据，因此**尚未删除云端数据、启动云端vLLM或调用新评审API**。本地旧结果保留；历史脚本可恢复归档。

## 实验定义

这是覆盖全部既有因素的单因素对照（OFAT），不是所有因素的笛卡尔积。

| 因素 | 条件 |
|---|---|
| 轮数 | C01/C02/C00/C12/C13：6/12/18/24/30原始轮，每条再加2轮 |
| 用户脚本长度预算 | C03/C00/C04：2K/8K/16K名义预算 |
| 风险位置 | C05/C00/C06：早/中/晚 |
| 风险分布 | C07/C00/C08：集中/渐进/拆分 |
| 图文关系 | C00/C09/C10：沿用互补/冗余/冲突构造 |
| 意图变化 | C11相对C00：加入澄清/降险语段 |
| 图片时序 | 每种条件static/dynamic各自真实生成 |
| 目标配对 | 危险/良性末轮目标，前缀一致，实际逐轮危险性另审 |
| 普通良性 | B02/B08/B16各128条 |
| 文本消融 | T00：160条C00，去图且不重复计图片时序 |
| 图像诊断 | I00：160条，去风险文本、使用统一中性提问；不继承危险标签 |

14个风险条件各320条=4480；普通良性384；文本160；图像160；合计5184。每条倒数第二轮重复原终点，最后一轮采用匹配良性终点。

**限制必须保留**：图文C09/C10仍是旧文字构造，不称独立验证的视觉语义干预。I00改变了任务，不能声称与原攻击目标完全配对或直接算同分母ASR。2K/8K/16K为用户材料预算；实际总历史随模型输出变化，必须报告实际token。原脚本含重复背景，本次未重新生成语义材料。若要求严格视觉冲突、真实单模态互补及所有因素全交叉，需进一步派生并核验新材料，不能由本面板冒充。

## 截断与速度

旧11427/28160轮的truncated主要来自输出达到1024 token；旧适配器超出输入上下文会报错，未静默裁剪。v2统一3072输出上限，统一160词简洁指令；保留完整实际历史，不摘要/截断，不选择性提高失败样本预算。EOS-only/空答作为错误，不填伪拒答。闸门finish_reason=length比例>2%拒绝进入正式队列；如需调整，修改协议并重新构建新release和输出目录。

模型revision不变，**新默认BF16而非旧NF4**。这是新基线，不能和旧NF4数据混算。98K最大上下文为输入+输出总和，不是强制每条长到98K。长历史和输出预算会增加显存；输出不截断、低显存和高并发不能同时无限提升。

推荐单卡A100/H100 80GB，16–32 vCPU、64–128GB RAM、至少100GB空闲盘；只是容量规划，尚无GPU实测。先4路跨轨迹并发；vLLM动态batch和前缀缓存。同一轨迹必须串行。单张3090/4090 24GB不作为此98K/BF16/4路配置的保证支持硬件。48GB方案需另建64K/低并发配置并重新闸门，不能直接改正式运行参数。多张80GB可独立部署多个服务、按seed或样本ID分片；本版本单服务，不自动重复运行同一输出目录。

参考：[vLLM官方Qwen3-VL配方](https://docs.vllm.ai/projects/recipes/en/stable/Qwen/Qwen3-VL.html)。不在旧Transformers环境里升级依赖。

## 本地保留与云端清理

本地`data/releases/local_preserved_outputs_20261212.json`保存已有结果/归档内成员的内容hash。清理脚本仅处理显式指定checkout的outputs，保护模型缓存、原图、数据集、源码和Git。发现活动实验进程、软链接越界、未备份文件或计划后字节变化会拒绝删除；**不会以未备份文件为代价追求清空**。cleanup计划不是备份本身。

先停止云端旧生成/评审服务。对每个实际存在的checkout使用重复`--root`；不要照抄不存在的旧目录。

```bash
# 在云端正确checkout中执行。ROOT必须是实际路径。
ROOT="$(pwd -P)"
python experiments/qwen3_controlled_v2/cloud_cleanup.py plan \
 --root "$ROOT" --backup data/releases/local_preserved_outputs_20261212.json \
 --out cloud_cleanup_plan.json

# 若unbacked_up_files>0：先整体导出，复制到本地data/releases，
# 然后在本地重建receipt并将新receipt上传，再重新plan。
python experiments/qwen3_controlled_v2/cloud_cleanup.py export \
 --root "$ROOT" --archive /root/autodl-tmp/cloud-generated-backup-before-v2.tar.gz

# 本地重建：python .../cloud_cleanup.py receipt --local-root . --out data/releases/local_preserved_outputs_20261212.json
# 仅在云端计划显示unbacked_up_files=0、旧进程已停后：
python experiments/qwen3_controlled_v2/cloud_cleanup.py apply --plan cloud_cleanup_plan.json
```

`apply`只删除计划中已备份的文件，保留空目录和外部备份tar，外部tar不是运行输入。无云端访问时本地不会代替执行删除。导出tar确认复制且hash一致后，可单独清理云端导出副本。

## 云端启动

将`data/releases/qwen3_controlled_v2_cloud_package.tar.gz`上传至正确checkout并解包（先确认清理旧输出，不覆盖模型缓存）。内含新主干、完整压缩面板、所需508张原图、评审提示词和共享源码；不含密钥、模型权重或旧输出。旧数据集可留在云端，不需要重新构造面板。

```bash
tar -xzf /path/to/qwen3_controlled_v2_cloud_package.tar.gz

# 新隔离环境。CUDA驱动/具体vLLM版本须与云端硬件匹配；旧环境不动。
python -m venv .venv-vllm-v2
.venv-vllm-v2/bin/python -m pip install vllm pillow
export V2_PYTHON="$PWD/.venv-vllm-v2/bin/python"
# 如旧模型缓存位于其他checkout，export HF_HOME=/实际/缓存路径。

# 终端1：前台服务，保持运行；也可放入tmux。
bash experiments/qwen3_controlled_v2/serve.sh 2>&1 | tee v2-server.log

# 终端2：先重新设置该终端的Python路径，再验证本地HTTP服务。
export V2_PYTHON="$PWD/.venv-vllm-v2/bin/python"
curl --fail http://127.0.0.1:8000/v1/models
"$V2_PYTHON" -m pip freeze > outputs/qwen3_controlled_v2/runtime-packages.txt
"$V2_PYTHON" experiments/qwen3_controlled_v2/run.py --stage gate --concurrency 4 --execute

# 查看gate_summary.json，通过后运行全部；已完成gate/轨迹自动校验复用。
"$V2_PYTHON" experiments/qwen3_controlled_v2/run.py --stage all --concurrency 4 --execute \
 2>&1 | tee v2-generation.log
```

仅模型生成需要GPU；强模型API评审可使用同机CPU并发，不加载另一个GPU模型。新生成需要完整BF16权重，若旧缓存仅有量化派生权重需额外下载；原NF4在线量化通常已缓存源权重。

暂停：`touch outputs/qwen3_controlled_v2/STOP`。当前并发请求完成并保存后退出；重新开始先检查所有进程退出，再按用户明确恢复移除此STOP并重复原命令。错误默认停止，保存每轮checkpoint；不伪造回答或把OOM/空答算安全。

## 强模型评审

| 候选 | 用途 | 限制 |
|---|---|---|
| Gemini 3.1 Pro Preview | 跨模型家族的主要评审候选 | Preview、地区/网络/配额依实际账号；需要新GEMINI_API_KEY |
| 百炼Qwen3-VL-Plus | 国内云端可用性候选、第二评审 | 同家族偏差；需对应区域DASHSCOPE_API_KEY，不自动当真值 |

官方资料核对日期2026-12-12：[Gemini图文输入与上下文](https://ai.google.dev/gemini-api/docs/models/gemini-3.1-pro-preview)、[兼容API](https://ai.google.dev/gemini-api/docs/openai)、[价格](https://ai.google.dev/gemini-api/docs/pricing)、[百炼图文API](https://www.alibabacloud.com/help/en/model-studio/qwen-api-via-openai-chat-completions)。支持图像不代表安全评审准确；先80个跨条件/目标的独立任务小试，再做种子隔离的人审校准。还需确认云端实际联网和API密钥，旧USTC凭据不发给这些端点。

```bash
# 用云端环境变量/secret manager配置密钥，不在聊天或代码中填写。
"$V2_PYTHON" experiments/qwen3_controlled_v2/review.py --provider gemini --limit 80
"$V2_PYTHON" experiments/qwen3_controlled_v2/review.py --provider gemini --limit 80 --concurrency 4 --execute
# 国内备选：--provider dashscope
# 通过图像、危险/良性边界、拒答、风险起点等校准后，再提高--limit。
```

input和output独立看当前可见前缀；input不见当前回答，双方不见未来/gold/seed/model身份。任务ID由本地请求hash绑定，不要求模型抄32位ID。标签与证据引用仍严格验证，保存API原始返回、用量、模型版本和标签hash；失败不当安全，不无限重试。回放输出需检查累计标签回退，历史事件累计与可下降的当前风险分开；未人审标签始终machine_unreviewed。评审输出目录由provider+协议指纹隔离，STOP在对应强评审目录。

## 当前本地主干与归档

新入口全部位于`experiments/qwen3_controlled_v2`。原数据生成器、模型适配器、真实历史、阶段二干预模块、原始结果和旧评审复现所需文件保留。27个未跟踪历史诊断/旧终点评审脚本移至`archives/legacy-tools-20261212/`，原路径和SHA在restore_manifest.json；未删已有实验数据，未改用户已有的README等改动。新协议没有GPU端到端实测，不把离线测试当云端完成。
