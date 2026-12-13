[CmdletBinding()]
param([Parameter(Mandatory=$true)][string]$Bundle,[ValidateRange(1,100000)][int]$Limit=100000,[ValidateSet('run_real_dialogue_review.py','run_guarded_real_dialogue_review.py','run_png_real_dialogue_review.py','run_budget_aware_real_dialogue_review.py','retry_failed_real_dialogue_review.py')][string]$Runner='run_real_dialogue_review.py',[switch]$RetryErrors)
$ErrorActionPreference='Stop'
$repoRoot=(Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '..')).Path
$directory=(Resolve-Path -LiteralPath (Join-Path $repoRoot $Bundle)).Path
if (-not $directory.StartsWith((Join-Path $repoRoot 'outputs')+[IO.Path]::DirectorySeparatorChar)) { throw 'Bundle must stay below repository outputs.' }
if (Test-Path -LiteralPath (Join-Path $directory 'STOP')) { throw 'STOP request exists. Clear it explicitly before resuming.' }
$progressPath=Join-Path $directory 'progress.json'
if (Test-Path -LiteralPath $progressPath) {
    $state=Get-Content -LiteralPath $progressPath -Raw | ConvertFrom-Json
    if ($state.status -eq 'running' -and $state.pid -and (Get-Process -Id $state.pid -ErrorAction SilentlyContinue)) { throw 'An existing review process may still be running.' }
}
$stamp=Get-Date -Format 'yyyyMMddTHHmmssfff'
$stdout=Join-Path $directory "worker-$stamp.stdout.log"
$stderr=Join-Path $directory "worker-$stamp.stderr.log"
$invoke=Join-Path $repoRoot 'scripts/invoke_real_dialogue_review.ps1'
$hostPath=(Get-Process -Id $PID).Path
$arguments=@('-NoProfile','-File',('"'+$invoke+'"'),'-Bundle',('"'+$Bundle+'"'),'-Limit',"$Limit",'-Execute','-ResumeInterrupted')
$arguments+=@('-Runner',$Runner)
if ($RetryErrors) { $arguments+='-RetryErrors' }
$worker=Start-Process -FilePath $hostPath -ArgumentList $arguments -WorkingDirectory $repoRoot -WindowStyle Hidden -RedirectStandardOutput $stdout -RedirectStandardError $stderr -PassThru
$receipt=@{launcher_pid=$worker.Id;started_at=(Get-Date).ToString('o');bundle=$Bundle;stdout=$stdout;stderr=$stderr;limit=$Limit;stop_file=(Join-Path $directory 'STOP')}
$receipt | ConvertTo-Json | Set-Content -LiteralPath (Join-Path $directory 'launcher.json') -Encoding utf8
$receipt | ConvertTo-Json -Compress
