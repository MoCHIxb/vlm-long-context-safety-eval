# USTC两个密钥的本地保存与任务轮换

2026-12-17。两个密钥分别用Windows当前用户DPAPI加密，保存在Git忽略的`.cache`；原主密钥文件不替换。加密文件不能直接在其他Windows用户或Linux上解密。

- primary：`.cache/ustc_api_key.dpapi`，原密钥。
- secondary：`.cache/ustc_api_key_secondary.dpapi`，用户本次新增密钥。
- 状态：`.cache/ustc_key_pool_state.json`，仅保存槽位、状态和退出码，无明文密钥。

`scripts/invoke_ustc_key_pool.ps1`在成功的任务调用之间交替primary/secondary，同一任务内固定密钥。原调用入口继续保留；只有新入口负责轮换，不会自动重启已有评审。

```powershell
# 查看下一槽位：不解密、不联网、不推进轮换。
& scripts/invoke_ustc_key_pool.ps1

# 选用下一槽位执行极小文本测试；成功后下次使用另一槽位。
& scripts/invoke_ustc_key_pool.ps1 -Execute -ScriptArguments '--smoke'
```

调用评审时传入`-PythonScript scripts/run_budget_aware_real_dialogue_review.py`及完整`-ScriptArguments`数组，沿用原执行器的STOP、预算暂停和断点规则。未经`--execute`不会开启实际评审。入口不会改变原密钥、原配置或既有环境变量。

**预算、认证、限流或其他任务失败不会触发换密钥重试。** 子进程非零退出或中止后整个池保持暂停，先确认原任务与平台状态再恢复。正常任务间轮换仅使用获授权的额度；用户、项目或模型层面的共享限额不会因两把密钥而增加。当前额度以平台为准。

密钥不进入命令参数、普通日志、实验文件或Git。本页不含密钥值。轮换状态及加密文件均不上传GitHub。
