[CmdletBinding()]
param(
    [string]$RuntimeDirectory = $env:PERSONAL_MODEL_DIR,
    [string]$PythonExecutable = $env:PERSONAL_PYTHON,
    [switch]$NoBrowser,
    [switch]$WithoutModel,
    [switch]$Cpu
)

$ErrorActionPreference = 'Stop'
$projectRoot = Split-Path -Parent $PSScriptRoot
if (-not $RuntimeDirectory) {
    $RuntimeDirectory = Join-Path $projectRoot '.personal-model'
}
$RuntimeDirectory = [IO.Path]::GetFullPath($RuntimeDirectory)
if (-not $env:PERSONAL_WORKBENCH_PORT) { $env:PERSONAL_WORKBENCH_PORT = '8012' }
if (-not $env:PERSONAL_MODEL_URL) { $env:PERSONAL_MODEL_URL = 'http://127.0.0.1:8081/v1' }
if (-not $env:PERSONAL_MODEL_NAME) { $env:PERSONAL_MODEL_NAME = 'qwen-work' }
$baseUrl = "http://127.0.0.1:$($env:PERSONAL_WORKBENCH_PORT)"
$modelUri = [uri]$env:PERSONAL_MODEL_URL
if ($modelUri.Host -ne '127.0.0.1' -or $modelUri.Scheme -ne 'http' -or $modelUri.AbsolutePath.TrimEnd('/') -ne '/v1') {
    throw '请将 PERSONAL_MODEL_URL 设为本机 127.0.0.1 的 /v1 HTTP 地址。'
}

function Get-LocalJson {
    param([string]$Url)
    try {
        Invoke-RestMethod -Uri $Url -TimeoutSec 2 -ErrorAction Stop
    } catch {
        return $null
    }
}

function Wait-LocalService {
    param([string]$Url, [Diagnostics.Process]$Process, [string]$LogFile)
    $deadline = [DateTime]::UtcNow.AddSeconds(45)
    do {
        $payload = Get-LocalJson $Url
        if ($payload) { return $payload }
        if ($Process.HasExited) { throw "本机服务启动失败。日志位于 $LogFile" }
        Start-Sleep -Milliseconds 500
    } while ([DateTime]::UtcNow -lt $deadline)
    throw "本机服务启动超时。日志位于 $LogFile"
}

function Resolve-WorkbenchPython {
    if ($PythonExecutable) { return $PythonExecutable }
    $packagePython = Join-Path $PSScriptRoot '.venv/Scripts/python.exe'
    if (Test-Path -LiteralPath $packagePython -PathType Leaf) { return $packagePython }
    $environment = Join-Path $projectRoot '.personal-venv'
    $environmentPython = Join-Path $environment 'Scripts/python.exe'
    if (-not (Test-Path -LiteralPath $environmentPython -PathType Leaf)) {
        $bootstrap = (Get-Command python.exe -ErrorAction Stop).Source
        Write-Host '正在创建工作台的独立 Python 环境。'
        & $bootstrap -m venv $environment | Out-Host
        if ($LASTEXITCODE -ne 0) { throw '无法创建工作台的 Python 环境。' }
    }
    return $environmentPython
}

$lockName = "Local\PersonalWorkbench-$($env:PERSONAL_WORKBENCH_PORT)-$($modelUri.Port)"
$launchLock = [Threading.Mutex]::new($false, $lockName)
$lockAcquired = $false
try {
    try { $lockAcquired = $launchLock.WaitOne(0) } catch [Threading.AbandonedMutexException] { $lockAcquired = $true }
    if (-not $lockAcquired) { throw '工作台正在启动，请稍后刷新网页。' }

    if (-not (Get-LocalJson "$baseUrl/api/status")) {
        $python = Resolve-WorkbenchPython
        & $python -c 'import fastapi, uvicorn, multipart, pypdf, docx, openpyxl' 2>$null
        if ($LASTEXITCODE -ne 0) {
            if ($PythonExecutable) { throw '指定的 Python 缺少工作台依赖，请使用工作台的独立环境。' }
            Write-Host '正在安装网页和文档解析依赖。'
            $requirements = Join-Path $PSScriptRoot 'requirements.txt'
            & $python -m pip install -r $requirements
            if ($LASTEXITCODE -ne 0) { throw '安装工作台依赖失败。' }
        }

        $dataRoot = $env:PERSONAL_WORKBENCH_DATA
        if (-not $dataRoot) { $dataRoot = Join-Path $PSScriptRoot 'data' }
        $logDir = Join-Path $dataRoot 'logs'
        $null = New-Item -ItemType Directory -Path $logDir -Force
        $appLog = Join-Path $logDir 'workbench-error.log'
        $appProcess = Start-Process -FilePath $python -WorkingDirectory $projectRoot -ArgumentList '-X', 'utf8', '-m', 'personal_workbench' -WindowStyle Hidden -PassThru -RedirectStandardOutput (Join-Path $logDir 'workbench-output.log') -RedirectStandardError $appLog
        $null = Wait-LocalService "$baseUrl/api/status" $appProcess $appLog
    }

    Write-Host "知识中台已启动。$baseUrl"
    if (-not $NoBrowser) { Start-Process $baseUrl }

    $activeDownload = $false
    $modelPath = Join-Path $RuntimeDirectory 'Qwen3.5-4B-Q4_K_M.gguf'
    $downloadMarker = Join-Path $RuntimeDirectory 'download-worker.json'
    if ((Test-Path -LiteralPath $downloadMarker) -and -not (Test-Path -LiteralPath $modelPath)) {
        try {
            $worker = Get-Content -LiteralPath $downloadMarker -Raw | ConvertFrom-Json
            $workerProcess = Get-Process -Id ([int]$worker.pid) -ErrorAction Stop
            $recordedStart = ([DateTimeOffset]$worker.startedUtc).UtcDateTime
            $activeDownload = [math]::Abs(($workerProcess.StartTime.ToUniversalTime() - $recordedStart).TotalSeconds) -lt 1
        } catch {
            $activeDownload = $false
        }
    }
    if ($activeDownload -and -not $WithoutModel) {
        Write-Host '本机模型正在后台下载，可在网页查看进度。'
    }

    if (-not $WithoutModel -and -not $activeDownload) {
        $modelListUrl = $modelUri.AbsoluteUri.TrimEnd('/') + '/models'
        $modelList = Get-LocalJson $modelListUrl
        if (-not $modelList) {
            $engineFolder = if ($Cpu) { 'llama-b13056-cpu' } else { 'llama-b13056-vulkan' }
            $engine = Join-Path $RuntimeDirectory $engineFolder
            $server = Join-Path $engine 'llama-server.exe'
            $model = Join-Path $RuntimeDirectory 'Qwen3.5-4B-Q4_K_M.gguf'
            if (-not (Test-Path -LiteralPath $server -PathType Leaf) -or -not (Test-Path -LiteralPath $model -PathType Leaf)) {
                & (Join-Path $PSScriptRoot 'setup-model.ps1') -RuntimeDirectory $RuntimeDirectory -Cpu:$Cpu
            }

            $device = 'none'
            if (-not $Cpu) {
                $deviceLines = & $server --list-devices 2>$null
                foreach ($line in $deviceLines) {
                    if ($line -match '^\s*([A-Za-z]+\d+):\s*.*(?:NVIDIA|GeForce)') {
                        $device = $Matches[1]
                        break
                    }
                }
                if ($device -eq 'none') { Write-Host '未检测到 NVIDIA 设备，本次使用 CPU 推理。' }
            }

            $logDir = Join-Path $RuntimeDirectory 'logs'
            $null = New-Item -ItemType Directory -Path $logDir -Force
            $engineLog = Join-Path $logDir 'model-error.log'
            $gpuLayers = if ($device -eq 'none') { '0' } else { 'all' }
            $serverArgs = @(
                '--model', ('"' + $model + '"'), '--host', '127.0.0.1', '--port', "$($modelUri.Port)",
                '--alias', $env:PERSONAL_MODEL_NAME, '--ctx-size', '8192', '--parallel', '1',
                '--reasoning', 'off', '--device', $device, '--gpu-layers', $gpuLayers, '--no-webui'
            )
            $modelProcess = Start-Process -FilePath $server -WorkingDirectory $engine -ArgumentList $serverArgs -WindowStyle Hidden -PassThru -RedirectStandardOutput (Join-Path $logDir 'model-output.log') -RedirectStandardError $engineLog
            $engineHealthUrl = $modelUri.GetLeftPart([UriPartial]::Authority) + '/health'
            $null = Wait-LocalService $engineHealthUrl $modelProcess $engineLog
            $modelList = Get-LocalJson $modelListUrl
        }
        if (-not ($modelList.data | Where-Object id -eq $env:PERSONAL_MODEL_NAME)) {
            throw "本机模型端口正在运行其他模型。期望模型名称为 $($env:PERSONAL_MODEL_NAME)。"
        }
        Write-Host "本机模型已就绪。$($env:PERSONAL_MODEL_NAME)"
    }
} finally {
    if ($lockAcquired) { $launchLock.ReleaseMutex() }
    $launchLock.Dispose()
}
