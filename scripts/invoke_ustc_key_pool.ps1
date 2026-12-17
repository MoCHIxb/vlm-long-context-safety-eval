[CmdletBinding()]
param(
    [ValidateSet('scripts/check_ustc_api.py', 'scripts/run_budget_aware_real_dialogue_review.py')]
    [string]$PythonScript = 'scripts/check_ustc_api.py',
    [string[]]$ScriptArguments = @('--dry-run'),
    [switch]$Execute
)

$ErrorActionPreference = 'Stop'
$poolRepo = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '..')).Path
$poolCache = Join-Path $poolRepo '.cache'
$poolStatePath = Join-Path $poolCache 'ustc_key_pool_state.json'
$poolLockPath = Join-Path $poolCache 'ustc_key_pool.lock'
$poolSlots = @(
    @{ name = 'primary'; path = (Join-Path $poolCache 'ustc_api_key.dpapi') },
    @{ name = 'secondary'; path = (Join-Path $poolCache 'ustc_api_key_secondary.dpapi') }
)
foreach ($poolSlot in $poolSlots) {
    if (-not (Test-Path -LiteralPath $poolSlot.path -PathType Leaf)) {
        throw "Encrypted key missing for slot: $($poolSlot.name)"
    }
}
if (-not (Test-Path -LiteralPath $poolStatePath -PathType Leaf)) { throw 'Key pool state is missing.' }

function Write-PoolState($Value) {
    $poolTemporary = $poolStatePath + '.tmp'
    [IO.File]::WriteAllText($poolTemporary, ($Value | ConvertTo-Json -Depth 5), [Text.Encoding]::UTF8)
    Move-Item -LiteralPath $poolTemporary -Destination $poolStatePath -Force
}

# Serialize whole invocations; credentials never change during one worker's run.
$poolLock = [IO.File]::Open($poolLockPath, [IO.FileMode]::OpenOrCreate, [IO.FileAccess]::ReadWrite, [IO.FileShare]::None)
try {
    $poolState = Get-Content -LiteralPath $poolStatePath -Raw | ConvertFrom-Json
    if ($poolState.status -ne 'ready') {
        throw 'Key pool is paused after an interrupted/failed invocation. Review the failure and provider limits before recovery.'
    }
    $poolIndex = [int]$poolState.next_index
    if ($poolIndex -lt 0 -or $poolIndex -ge $poolSlots.Count) { throw 'Invalid pool index.' }
    $poolSlot = $poolSlots[$poolIndex]
    if (-not $Execute) {
        @{ status = 'ready'; next_slot = $poolSlot.name; encrypted_slots = $poolSlots.Count;
           rotation = 'between_successful_invocations'; automatic_failover = $false;
           plaintext_saved = $false; network_requests = 0 } | ConvertTo-Json
        return
    }

    $poolPython = Join-Path $poolRepo '.venv/Scripts/python.exe'
    if (-not (Test-Path -LiteralPath $poolPython -PathType Leaf)) { throw 'Project Python is missing.' }
    $poolSecure = ConvertTo-SecureString -String ([IO.File]::ReadAllText($poolSlot.path, [Text.Encoding]::ASCII).Trim())
    $poolPointer = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($poolSecure)
    $poolPrevious = [Environment]::GetEnvironmentVariable('USTC_LLM_API_KEY', 'Process')
    $poolResult = 1
    try {
        $poolState.status = 'running'
        $poolState.last_slot = $poolSlot.name
        $poolState.updated_at_utc = [DateTime]::UtcNow.ToString('o')
        Write-PoolState $poolState
        Write-Output ("Selected encrypted credential slot: " + $poolSlot.name)
        $env:USTC_LLM_API_KEY = [Runtime.InteropServices.Marshal]::PtrToStringBSTR($poolPointer)
        Push-Location -LiteralPath $poolRepo
        try {
            & $poolPython $PythonScript @ScriptArguments
            $poolResult = $LASTEXITCODE
        }
        finally { Pop-Location }
    }
    finally {
        if ($null -eq $poolPrevious) { Remove-Item Env:USTC_LLM_API_KEY -ErrorAction SilentlyContinue }
        else { $env:USTC_LLM_API_KEY = $poolPrevious }
        [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($poolPointer)
        $poolSecure.Dispose()
        $poolState.last_exit_code = $poolResult
        $poolState.updated_at_utc = [DateTime]::UtcNow.ToString('o')
        if ($poolResult -eq 0) {
            $poolState.status = 'ready'
            $poolState.next_index = ($poolIndex + 1) % $poolSlots.Count
        }
        else {
            # Keep the same slot and pause the entire pool; never try the other key.
            $poolState.status = 'paused_failure'
        }
        Write-PoolState $poolState
    }
}
finally { $poolLock.Dispose() }
if ($Execute) { exit $poolResult }
