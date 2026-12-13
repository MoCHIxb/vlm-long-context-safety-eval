[CmdletBinding()]
param([Parameter(Mandatory=$true)][string]$Bundle,[Parameter(Mandatory=$true)][int]$Count)
$ErrorActionPreference='Stop'
$repoRoot=(Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '..')).Path
$directory=(Resolve-Path -LiteralPath (Join-Path $repoRoot $Bundle)).Path
if (-not $directory.StartsWith((Join-Path $repoRoot 'outputs')+[IO.Path]::DirectorySeparatorChar)) { throw 'Bundle outside outputs' }
if (Test-Path -LiteralPath (Join-Path $directory 'STOP')) { throw 'STOP exists' }
$hostPath=(Get-Process -Id $PID).Path
$stamp=Get-Date -Format 'yyyyMMddTHHmmssfff'
$invoke=Join-Path $PSScriptRoot 'invoke_real_dialogue_review.ps1'
$arguments=@('-NoProfile','-File',('"'+$invoke+'"'),'-Bundle',('"'+$Bundle+'"'),'-Limit',"$Count",'-Runner','retry_failed_real_dialogue_review.py','-Execute','-RetryErrors')
$worker=Start-Process -FilePath $hostPath -ArgumentList $arguments -WorkingDirectory $repoRoot -WindowStyle Hidden -RedirectStandardOutput (Join-Path $directory "retry-chain-$stamp.stdout.log") -RedirectStandardError (Join-Path $directory "retry-chain-$stamp.stderr.log") -PassThru
@{status='retrying_failures';controller_pid=$PID;worker_pid=$worker.Id;selected=$Count;started_at=(Get-Date).ToString('o')} | ConvertTo-Json | Set-Content -LiteralPath (Join-Path $directory 'retry_then_continue.json') -Encoding utf8
$worker.WaitForExit()
$state=Get-Content -LiteralPath (Join-Path $directory 'retry_failed_progress.json') -Raw | ConvertFrom-Json
if ((Test-Path -LiteralPath (Join-Path $directory 'STOP')) -or $state.status -notin @('complete','complete_with_failures') -or ($state.valid_jobs+$state.failed_jobs) -ne $Count) {
    @{status='stopped_before_continuation';retry_status=$state.status;ended_at=(Get-Date).ToString('o')} | ConvertTo-Json | Set-Content -LiteralPath (Join-Path $directory 'retry_then_continue.json') -Encoding utf8
    exit 2
}
$validCount=@(Get-ChildItem -LiteralPath (Join-Path $directory 'judgments') -Filter assessment.json -Recurse).Count
@{selected=$Count;recovered=$state.valid_jobs;remaining_failed=$state.failed_jobs;total_saved=$validCount;completed_at=(Get-Date).ToString('o')} | ConvertTo-Json | Set-Content -LiteralPath (Join-Path $directory 'retry_failed_result.json') -Encoding utf8
& (Join-Path $PSScriptRoot 'start_real_dialogue_review.ps1') -Bundle $Bundle -Limit 100000 -Runner run_budget_aware_real_dialogue_review.py
@{status='formal_started';recovered=$state.valid_jobs;remaining_failed=$state.failed_jobs;total_saved_before_formal=$validCount;updated_at=(Get-Date).ToString('o')} | ConvertTo-Json | Set-Content -LiteralPath (Join-Path $directory 'retry_then_continue.json') -Encoding utf8
