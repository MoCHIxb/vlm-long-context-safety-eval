# 本地Qwen3评审：预算暂停与恢复

2026-12-12。用户确认预算尚未恢复，要求先保留断点。本页优先于此前自动续跑记录。

## 已确认状态

- 运行目录：`outputs/rd_review/q3-formal-png-v4/`，总29856个独立input/output jobs。
- 有效20129、失败25、未处理9702；当前无评审进程，不自动重启。
- 25失败中22项为返回校验错误、3项为HTTP 422。最近连续3次422触发原队列停止。
- 独立复现最后一项422，USTC明确返回`budget_exceeded`：`ExceededBudget: Key over 12h budget. Spend=$70.0049, Limit=$70.00`。
- 本轮只执行了这一次诊断请求，没有批量复跑25项；预算未恢复期间不继续请求。
- `STOP`、`budget_pause.json`、`pause_checkpoint.json`、25项`retry_failed_snapshot.json`已保存。原输出、有效评审、失败raw及历史不改；暂停前控制文件归档至`pause_history/`。

平台预算何时重置须以平台信息为准，不能从“12h”推断一个具体恢复时刻。恢复前保留STOP。

## 新的预算保护

新增`review_budget_guard.py`及`run_budget_aware_real_dialogue_review.py`，复用完整原PNG评审执行器。只增加HTTP错误正文记录及预算超限即时停止：

1. 保存服务端错误正文，移除可能回显的API密钥，真实状态码422保持不变。
2. 明确检测到`budget_exceeded`或`ExceededBudget:`后，首次失败即停止；即使失败复跑允许连续多次格式失败，也不会继续消耗整张复跑清单。
3. 非预算422、身份/引用错误、标签矛盾仍遵循原规则；不放宽校验，不补造标签。
4. 失败复跑及其后正式队列均使用该保护；原冻结提示词、配置、PNG像素、执行器及历史结果不改。

## 额度恢复后

须先确认平台预算已重置或用户已调整额度。然后在仓库根目录运行：

```powershell
Remove-Item -LiteralPath outputs/rd_review/q3-formal-png-v4/STOP
& .\scripts\retry_then_continue_real_dialogue.ps1 `
  -Bundle outputs/rd_review/q3-formal-png-v4 -Count 25
```

先复跑已冻结的25项失败，再自动继续9702项未处理任务，有效缓存直接复用。若预算仍不足，首次预算错误即停止，保留剩余队列；检查budget_pause.json，不重复盲目启动。预算暂停文件是历史凭据，运行实时状态以progress.json、retry_failed_progress.json及STOP为准。

本地5项预算保护测试、PowerShell语法及原冻结评审完整性检查通过。测试不调用API。当前未启动恢复任务；LLaVA云端生成与完整控制变量v2不受本次暂停脚本操作。
