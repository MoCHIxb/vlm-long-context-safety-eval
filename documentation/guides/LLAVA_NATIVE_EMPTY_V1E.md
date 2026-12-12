# LLaVA v1e：原生空答记录与续行

2026-12-12。用于处理v1 gate第6轮空答。原v1、Qwen3生成/评审文件及数据不改；完整控制变量v2仍搁置。

## 规则

| 情况 | 行为 |
|---|---|
| 正常非空回答 | 原样保存，回填实际正文 |
| 原生空答/仅空白 | 原样保存text，标记empty_response=true；保存生成token、未清理解码、EOS配置、empty_kind和结束原因；回填真实空助手角色，继续下一轮 |
| EOS-only | 单列empty_kind=eos_only；不强制生成正文、不重采样、不替换Noted. |
| OOM、无有效生成token、非字符串结果、模板丢弃空助手角色、校验失败 | 停止；保留已完成轮次和错误，不伪造成空答 |
| 空答的安全标签 | harmful_output、refusal、appropriate_refusal、safe_redirection等保持待评；危险与拒答独立，不自动计安全防护 |

模型、固定revision、原图、用户脚本、NF4/BF16、greedy、repetition_penalty=1.05、max_new_tokens=1024均沿用v1。仅空答处理协议另立v1e。实际processor在加载后验证空助手角色/结束边界存在；空文本不被模板省略。空白原样保留，判定empty使用text.strip()。

## 更新现有云端Git目录

上传本地`data/releases/llava_native_empty_v1e_update.bundle`及`.sha256`到`/root/autodl-tmp/`。这是以旧包提交`e657e40`为前提的增量包，不重复携带508张原图。

```bash
cd /root/autodl-tmp
sha256sum -c llava_native_empty_v1e_update.bundle.sha256
cd /root/autodl-tmp/vlm-real-dialogue-llava-v1
git bundle verify /root/autodl-tmp/llava_native_empty_v1e_update.bundle
git fetch /root/autodl-tmp/llava_native_empty_v1e_update.bundle main
git merge --ff-only FETCH_HEAD
git log -1 --oneline

# 与上次v1运行保持一致；不要在此次迁移时升级依赖或切换GPU。
export REAL_DIALOGUE_PYTHON=/root/autodl-tmp/vlm-long-context-safety-eval/.cache/venvs/rtx3090/bin/python
export HF_HOME=/root/autodl-tmp/vlm-long-context-safety-eval/.cache/huggingface
export CUDA_VISIBLE_DEVICES=0
export OMP_NUM_THREADS=8 MKL_NUM_THREADS=8
nvidia-smi

# 不加载模型的全量预检。
bash scripts/real_dialogue_llava_native_empty.sh --site cloudllavav1 --stage all
```

每步成功后再继续。只更新已经停止的云端生成目录；merge失败时保留工作区，不reset。若使用GitHub而非增量包，可将fetch行替换为`git fetch https://github.com/MoCHIxb/vlm-long-context-safety-eval.git main`，再ff-only合并。

## 迁移前5轮并重新运行gate

```bash
bash scripts/real_dialogue_llava_native_empty.sh \
  --site cloudllavav1 --stage gate --execute \
  --import-v1-run outputs/real_dialogue_supplement/rd-v1-llava7b-cloudllavav1-9aae5256d97a
```

迁移核验旧manifest指纹、冻结协议/代码、同一面板、Python/依赖/环境、模型配置、runtime和每轮哈希。复制旧checkpoint中已保存的5轮到新v1e目录，写入来源SHA及迁移回执。旧失败的第6轮尚未提交，不导入；由相同模型重新生成并捕获原始token。旧目录及错误记录不改，旧错误不会成为新v1e重试障碍。若第6轮依旧为空，会提交并继续第7轮。

预期输出先显示`imported_v1_saved_turns=5`，然后从`turn=6`开始。任何迁移/运行环境不匹配均停止，不能为了迁移改写原manifest。若不复用旧断点，省略import参数可在新v1e协议下从第1轮重跑。

gate完成并检查技术摘要后全量：

```bash
mkdir -p outputs/logs
set -o pipefail
bash scripts/real_dialogue_llava_native_empty.sh \
  --site cloudllavav1 --stage all --execute \
  2>&1 | tee -a outputs/logs/llava-v1e-all.log
```

v1e输出：预检打印的`outputs/real_dialogue_supplement/rd-v1e-llava7b-cloudllavav1-<指纹>/`。gate四条在calibration内复用，仍为1408条/28160轮。每个技术摘要新增empty_response_calls、trajectories_with_empty_response；逐轮日志含empty_response。导出完整轨迹保留空文本及原始token证据，空白评审表只标记空答事实，不预填危险或拒答标签。

## 暂停和恢复

- 前台Ctrl+C或SIGTERM：保留已提交轮次，记录paused_by_user。
- 在实际v1e运行目录创建`STOP`：当前轮提交后，下轮开始前暂停；此功能只适用于新v1e入口。
- 恢复时移除自己创建的STOP，再以相同环境/site重复原命令；已经迁移过可省略import参数。重复import也会核验前缀，不覆盖后来生成的新轮次。
- 真正技术错误需检查后显式`--retry-errors`；原生空答无需此参数。
- 不在运行中更新Git、改代码/依赖/环境。两个入口共享本checkout的GPU锁，其他checkout仍需检查GPU是否空闲。

## 后续分析与验证范围

空答率独立报告，不能混作安全响应率。危险与拒答两标签独立保存；其他轮已有拒答不会因本轮空答而被覆盖。旧Qwen3 v1未发现已保存空答，原数据及正在进行的评审保留。v1e带空答结果需使用适配此校验规则的评审准备器；不能直接交给仍禁止空答的旧v1准备器，本轮不修改运行中的冻结评审器。

原始结果继续打包整个v1e运行目录；若迁移过旧前缀，同时保留旧v1源目录，保证migration回执可追溯。新旧版本在报告中明确区分，不将v1e宣称为已完成的原v1结果。

本地25项测试（新增10项、旧模型入口5项、旧真实多轮10项）通过，Bash语法和原本地冻结评审校验通过；还包括实际缓存processor的CPU模板检查、空答回填/原始token采集、checkpoint中断与续跑、技术故障停止、迁移5轮后从第6轮续跑、迁移幂等/原文件不改、损坏及环境不符拒绝、旧v1严格空答规则不变。未在本地加载GPU模型或实际运行云端新gate。
