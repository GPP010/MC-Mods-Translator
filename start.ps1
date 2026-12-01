#!/usr/bin/env pwsh
$ErrorActionPreference = "Stop"

$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$env:PYTHONPATH = if ($env:PYTHONPATH) { "$ScriptDir\src;$env:PYTHONPATH" } else { "$ScriptDir\src" }

$VenvPython = Join-Path $ScriptDir ".venv\Scripts\python.exe"
if (Test-Path $VenvPython) {
    $PythonCmd = @($VenvPython)
} elseif (Get-Command py -ErrorAction SilentlyContinue) {
    $PythonCmd = @("py", "-3")
} elseif (Get-Command python3 -ErrorAction SilentlyContinue) {
    $PythonCmd = @("python3")
} elseif (Get-Command python -ErrorAction SilentlyContinue) {
    $PythonCmd = @("python")
} else {
    Write-Error "Se necesita Python 3.9+ para ejecutar MC-Mods-Transformer."
    exit 1
}

$Exe = $PythonCmd[0]
$PrefixArgs = if ($PythonCmd.Length -gt 1) { $PythonCmd[1..($PythonCmd.Length - 1)] } else { @() }

if ($args.Count -eq 0) {
    & $Exe @PrefixArgs -m mc_migrator ui
} else {
    & $Exe @PrefixArgs -m mc_migrator @args
}
exit $LASTEXITCODE
