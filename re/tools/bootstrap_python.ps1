# Compatibility entry point for the former research-tree location.
param(
    [string]$RepoRoot, [string]$WorkDir, [string]$Sha256,
    [string[]]$Sources, [int]$IdleSeconds, [int]$TotalSeconds
)

$entry = Join-Path $PSScriptRoot '../../build_support/bootstrap_python.ps1'
if ($MyInvocation.InvocationName -eq '.') {
    . $entry @PSBoundParameters
} else {
    & $entry @PSBoundParameters
}
