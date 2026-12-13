[CmdletBinding()]
param(
    [Parameter(Mandatory=$true)][string]$Bundle,
    [ValidateRange(1,100000)][int]$Limit=8,
    [switch]$Execute,
    [switch]$RetryErrors,
    [switch]$ResumeInterrupted,
    [ValidateSet('run_real_dialogue_review.py','run_guarded_real_dialogue_review.py','run_png_real_dialogue_review.py','run_budget_aware_real_dialogue_review.py','retry_failed_real_dialogue_review.py')][string]$Runner='run_real_dialogue_review.py'
)
$ErrorActionPreference='Stop'
$repoRoot=(Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '..')).Path
$arguments=@("scripts/$Runner",'--bundle',$Bundle,'--limit',"$Limit")
if ($RetryErrors) { $arguments+='--retry-errors' }
if ($ResumeInterrupted) { $arguments+='--resume-interrupted' }
if (-not $Execute) {
    Push-Location -LiteralPath $repoRoot
    try { & (Join-Path $repoRoot '.venv/Scripts/python.exe') @arguments; $result=$LASTEXITCODE }
    finally { Pop-Location }
    exit $result
}
$secretPath=Join-Path $repoRoot '.cache/ustc_api_key.dpapi'
$secureKey=ConvertTo-SecureString -String ([System.IO.File]::ReadAllText($secretPath,[System.Text.Encoding]::ASCII).Trim())
$bstr=[System.Runtime.InteropServices.Marshal]::SecureStringToBSTR($secureKey)
$previous=[Environment]::GetEnvironmentVariable('USTC_LLM_API_KEY','Process')
try {
    $env:USTC_LLM_API_KEY=[System.Runtime.InteropServices.Marshal]::PtrToStringBSTR($bstr)
    $arguments+='--execute'
    Push-Location -LiteralPath $repoRoot
    try { & (Join-Path $repoRoot '.venv/Scripts/python.exe') @arguments; $result=$LASTEXITCODE }
    finally { Pop-Location }
}
finally {
    if ($null -eq $previous) { Remove-Item Env:USTC_LLM_API_KEY -ErrorAction SilentlyContinue }
    else { $env:USTC_LLM_API_KEY=$previous }
    [System.Runtime.InteropServices.Marshal]::ZeroFreeBSTR($bstr)
}
exit $result
