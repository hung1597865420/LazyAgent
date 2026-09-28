param(
    [switch]$SkipMcpSetup
)

$ErrorActionPreference = "Stop"
$root = $PSScriptRoot
$marketplace = Join-Path $root ".agents\plugins\marketplace.json"
$plugin = Join-Path $root "plugins\lazyagent\.codex-plugin\plugin.json"

if (-not (Get-Command codex -ErrorAction SilentlyContinue)) {
    throw "Codex CLI not found. Install Codex, restart PowerShell, then run this script again."
}
if (-not (Test-Path -LiteralPath $marketplace) -or -not (Test-Path -LiteralPath $plugin)) {
    throw "Run this script from a complete LazyAgent repository checkout."
}
if (-not $SkipMcpSetup) {
    if (-not (Get-Command python -ErrorAction SilentlyContinue)) {
        throw "Python not found. Install Python 3.10+ or rerun with -SkipMcpSetup for skill-only install."
    }
    & python (Join-Path $root "merge_settings.py")
    if ($LASTEXITCODE -ne 0) { throw "LazyAgent MCP setup failed." }
}

$listed = (& codex plugin marketplace list | Out-String)
if ($LASTEXITCODE -ne 0) { throw "Could not list Codex plugin marketplaces." }
if ($listed -notmatch "(?m)^lazyagent(?:\s|$)") {
    & codex plugin marketplace add $root
    if ($LASTEXITCODE -ne 0) {
        # Another setup may have added it between list and add.
        $listed = (& codex plugin marketplace list | Out-String)
        if ($LASTEXITCODE -ne 0 -or $listed -notmatch "(?m)^lazyagent(?:\s|$)") {
            throw "Could not add LazyAgent marketplace."
        }
    }
}
& codex plugin add "lazyagent@lazyagent"
if ($LASTEXITCODE -ne 0) { throw "Could not install LazyAgent plugin." }

Write-Host "LazyAgent plugin installed. Start a new Codex thread to load its skill and MCP tools." -ForegroundColor Green
