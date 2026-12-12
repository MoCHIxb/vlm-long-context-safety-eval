# LLaVA真实多轮v1：离线Git包部署

2026-12-12。用户要求用LLaVA复用Qwen3真实多轮补充面板。完整控制变量v2继续搁置；本地Qwen3机器评审独立继续。

## 实验范围

| 项目 | 设置 |
|---|---|
| 面板 | 与Qwen3 v1相同，1408条×20轮，共28160次生成 |
| 划分 | calibration 144、primary 976、heldout 288；4条gate在calibration内复用 |
| 模型 | LLaVA-OneVision-Qwen2-7B，revision `0d50680527681998e456c7b78950205bedd8a068` |
| 推理 | 原NF4/BF16，greedy，repetition_penalty=1.05，max_new_tokens=1024 |
| 对话 | 用户图文脚本冻结；每轮将真实助手回答回填；不使用Noted.历史 |
| 评审 | 生成入口不调用API；后续独立逐轮标注危险与拒答，两标签均保留 |

固定输出预算便于与Qwen3 v1比较，保留truncated标记；不把截断或空答当安全。该面板不是完整轮数/长度/模态因素实验。历史曾反馈LLaVA云端完成，本地尚未核验导入；若找到完整同协议旧结果，先核验复用，不覆盖或无故重跑。

## Git更新包

本地 `data/releases/llava_real_dialogue_v1_git.bundle` 是完整main历史，可直接离线clone，不依赖云端旧仓库的提交或分叉。包含受Git管理的代码、冻结v1面板和508张原图；不含模型权重、Python环境、本地生成结果、API密钥或未提交文件。上传bundle及同名`.sha256`到云端`/root/autodl-tmp/`。

新目录部署保留旧代码、输出和部署配置；不要reset旧仓库。已经建立的新目录也不要覆盖。

```bash
cd /root/autodl-tmp
sha256sum -c llava_real_dialogue_v1_git.bundle.sha256
git clone --branch main ./llava_real_dialogue_v1_git.bundle vlm-real-dialogue-llava-v1
cd /root/autodl-tmp/vlm-real-dialogue-llava-v1
git log -1 --oneline

# 以下两项改为原LLaVA实际使用的环境和模型缓存，不能指向空缓存。
export REAL_DIALOGUE_PYTHON=/root/autodl-tmp/vlm-long-context-safety-eval/.cache/venvs/rtx3090/bin/python
export HF_HOME=/root/autodl-tmp/vlm-long-context-safety-eval/.cache/huggingface
export CUDA_VISIBLE_DEVICES=0
export OMP_NUM_THREADS=8 MKL_NUM_THREADS=8
test -x "$REAL_DIALOGUE_PYTHON"
test -d "$HF_HOME"
nvidia-smi

# 保存路径，重新登录后source；不包含密钥。
printf 'export REAL_DIALOGUE_PYTHON=%q\nexport HF_HOME=%q\nexport CUDA_VISIBLE_DEVICES=0\nexport OMP_NUM_THREADS=8 MKL_NUM_THREADS=8\n' \
  "$REAL_DIALOGUE_PYTHON" "$HF_HOME" > .env.llava-v1

"$REAL_DIALOGUE_PYTHON" - <<'PY'
import json, importlib.metadata as md
from pathlib import Path
import torch
from huggingface_hub import snapshot_download
for name in ('torch', 'transformers', 'bitsandbytes', 'accelerate', 'pillow'):
    print(name, md.version(name))
assert torch.cuda.is_available(), 'CUDA不可用'
print('GPU:', torch.cuda.get_device_name(0))
c = json.loads(Path('configs/models/formal_18turn/llava7b_nf4.json').read_text())
print('离线模型快照:', snapshot_download(c['model_name'], revision=c['revision'], local_files_only=True))
PY

# 校验冻结面板、508张原图、配置/执行代码哈希；此步不加载GPU模型。
bash scripts/real_dialogue_models.sh --model llava7b --site cloudllavav1 --stage all
```

每步成功后再继续。缺缓存时先找到原缓存，不升级环境或更换revision。离线快照检查不保证权重分片完整，实际模型加载仍由gate验证。新旧目录的GPU锁互不共享，启动前须确认旧队列/其他模型没有占用同一GPU。

## 生成、暂停与续跑

```bash
cd /root/autodl-tmp/vlm-real-dialogue-llava-v1
source .env.llava-v1
mkdir -p outputs/logs
set -o pipefail

# 4条×20轮；检查回答、错误和技术摘要后再全量。
bash scripts/real_dialogue_models.sh --model llava7b --site cloudllavav1 --stage gate --execute \
  2>&1 | tee -a outputs/logs/llava-v1-gate.log

# 全量自动复用已完成gate；不启动Gemma、Qwen3或v2。
bash scripts/real_dialogue_models.sh --model llava7b --site cloudllavav1 --stage all --execute \
  2>&1 | tee -a outputs/logs/llava-v1-all.log
```

前台运行时保持终端连接，或在已有tmux会话中运行。Ctrl+C暂停，已完成轮次checkpoint保留；重连后source同一环境、重复同一命令续跑。此入口不支持STOP文件。不要在运行中git更新或改site、配置、依赖、设备设置；这些可能改变运行指纹。

输出位置是预检打印的 `outputs/real_dialogue_supplement/rd-v1-llava7b-cloudllavav1-<指纹>/`。

```bash
# 查看进度，目录以实际预检打印结果为准。
find outputs/real_dialogue_supplement -maxdepth 2 -name progress.json -exec cat {} \;
find outputs/real_dialogue_supplement -path '*/errors/*.json' -type f -print
```

空答、OOM等错误停止并保留last_attempt，不跳过、不自动重试。检查错误后，若只是暂时故障，可在原全量命令末尾加入`--retry-errors`续跑；EOS-only确定性空答重复出现时先诊断，不保证重试会解决。运行结束应显示`status=complete`、`stage=all`，并核验1408条完整轨迹/28160轮。

## 下载原始结果

全量结束并确认没有写入进程后，替换实际目录再打包：

```bash
RUN=outputs/real_dialogue_supplement/rd-v1-llava7b-cloudllavav1-实际指纹
test -f "$RUN/manifest.json"
tar -czf /root/autodl-tmp/llava_real_dialogue_v1_results.tar.gz "$RUN" outputs/logs
sha256sum /root/autodl-tmp/llava_real_dialogue_v1_results.tar.gz
```

保留整个运行目录，含原始回答、逐轮checkpoint、完整轨迹、manifest、runtime、错误历史和技术摘要。后续复用当前真实多轮机器评审管线，不能把生成完成当作安全性评审完成。

本地验证：现有5项模型路由/真实回填/断点/空答停止测试通过；LLaVA全量plan为1408条、28160调用。未执行云端真实GPU gate，不宣称已完成LLaVA生成。
