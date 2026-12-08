[CmdletBinding()]
param(
    [ValidateSet('Both','Codex','WorkBuddy')]
    [string]$Client = 'Both'
)

$ErrorActionPreference = 'Stop'
$project = Split-Path -Parent $PSScriptRoot
$python = Join-Path $project '.personal-venv/Scripts/python.exe'
$bridge = Join-Path $PSScriptRoot 'sync_bridge.py'
$hook = Join-Path $PSScriptRoot 'sync_codex_hook.py'
if (-not (Test-Path -LiteralPath $python)) { throw '找不到工作台独立 Python 环境。' }
& $python -c 'from mcp.server.fastmcp import FastMCP'
if ($LASTEXITCODE -ne 0) { throw '当前独立 Python 环境缺少 MCP 依赖。' }

function Write-Settings {
    param([string]$Path,$Content)
    $pending = "$Path.workbench.tmp"
    [IO.File]::WriteAllText($pending, ($Content | ConvertTo-Json -Depth 100), [Text.UTF8Encoding]::new($false))
    [IO.File]::Move($pending, $Path, $true)
}

if ($Client -in @('Both','Codex')) {
    $codex = (Get-Command codex -ErrorAction Stop).Source
    & $codex mcp get workbench-sync *> $null
    if ($LASTEXITCODE -ne 0) {
        & $codex mcp add workbench-sync -- $python $bridge --client codex
        if ($LASTEXITCODE -ne 0) { throw 'Codex MCP 注册失败。' }
    } else {
        $current = (& $codex mcp get workbench-sync --json | ConvertFrom-Json)
        if (($current | ConvertTo-Json -Depth 15 -Compress) -notmatch 'sync_bridge\.py') {
            throw 'Codex 中已有同名连接器，请核对配置。'
        }
    }
    $codexDirectory = $env:CODEX_HOME
    if (-not $codexDirectory) { $codexDirectory = Join-Path $env:USERPROFILE '.codex' }
    $hookFile = Join-Path $codexDirectory 'hooks.json'
    $config = if (Test-Path -LiteralPath $hookFile) { Get-Content -LiteralPath $hookFile -Raw | ConvertFrom-Json -AsHashtable } else { @{} }
    if (-not $config.hooks) { $config.hooks = @{} }
    $pythonQuoted = "'" + $python.Replace("'", "''") + "'"
    $hookQuoted = "'" + $hook.Replace("'", "''") + "'"
    $launcher = (Get-Command pwsh -ErrorAction Stop).Source
    $invocation = '& ' + $pythonQuoted + ' -B ' + $hookQuoted
    $encoded = [Convert]::ToBase64String([Text.Encoding]::Unicode.GetBytes($invocation))
    $launcherQuoted = '"' + $launcher + '"'
    $command = "$launcherQuoted -NoProfile -EncodedCommand $encoded"
    foreach ($name in @('UserPromptSubmit','Stop')) {
        $array = @($config.hooks[$name] | Where-Object { $_ })
        $seen = @($array | ForEach-Object { $_.hooks } | Where-Object command -eq $command).Count
        if (-not $seen) {
            $config.hooks[$name] = $array + @(@{ hooks = @(@{ type = 'command'; command = $command; timeout = 12 }) })
        }
    }
    Write-Settings $hookFile $config
    Write-Host 'Codex 已注册中台连接器和同步 Hooks。'
}

if ($Client -in @('Both','WorkBuddy')) {
    $base = Join-Path $env:USERPROFILE '.workbuddy'
    $configFile = Join-Path $base 'mcp.json'
    $config = if (Test-Path -LiteralPath $configFile) { Get-Content -LiteralPath $configFile -Raw | ConvertFrom-Json -AsHashtable } else { @{} }
    if (-not $config.mcpServers) { $config.mcpServers = @{} }
    if ($config.mcpServers.Contains('workbench-sync') -and @($config.mcpServers['workbench-sync'].args) -notcontains $bridge) {
        throw 'WorkBuddy 中已有同名连接器，请核对配置。'
    }
    $config.mcpServers['workbench-sync'] = @{ command = $python; args = @($bridge,'--client','workbuddy') }
    Write-Settings $configFile $config
    $skill = Join-Path $base 'skills/workbench-sync'
    New-Item -ItemType Directory -Path $skill -Force | Out-Null
    Copy-Item -LiteralPath (Join-Path $PSScriptRoot 'workbuddy-sync-skill.md') -Destination (Join-Path $skill 'SKILL.md')
    Write-Host 'WorkBuddy 已注册本机连接器，并安装「同步到中台」入口技能。'
}
