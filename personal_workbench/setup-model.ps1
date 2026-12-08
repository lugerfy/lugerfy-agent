[CmdletBinding()]
param(
    [string]$RuntimeDirectory = $env:PERSONAL_MODEL_DIR,
    [switch]$Cpu
)

$ErrorActionPreference = 'Stop'
$projectRoot = Split-Path -Parent $PSScriptRoot
if (-not $RuntimeDirectory) {
    $RuntimeDirectory = Join-Path $projectRoot '.personal-model'
}
$RuntimeDirectory = [IO.Path]::GetFullPath($RuntimeDirectory)
$null = New-Item -ItemType Directory -Path $RuntimeDirectory -Force

function Install-VerifiedFile {
    param(
        [string]$Url,
        [string]$Path,
        [long]$Length,
        [string]$Sha256
    )

    if (Test-Path -LiteralPath $Path -PathType Leaf) {
        $current = Get-Item -LiteralPath $Path
        if ($current.Length -eq $Length -and (Get-FileHash -LiteralPath $Path).Hash -eq $Sha256) {
            return
        }
        throw "文件校验失败，请移走旧文件后重试。$Path"
    }

    $partial = "$Path.part"
    if ((Test-Path -LiteralPath $partial) -and (Get-Item -LiteralPath $partial).Length -gt $Length) {
        throw "下载中的文件超出预期大小，请移走后重试。$partial"
    }
    if (-not (Test-Path -LiteralPath $partial) -or (Get-Item -LiteralPath $partial).Length -lt $Length) {
        Write-Host "正在下载 $([IO.Path]::GetFileName($Path))，可在下次启动时续传。"
        for ($attempt = 1; $attempt -le 4; $attempt++) {
            & curl.exe --fail --location --connect-timeout 20 --speed-time 45 --speed-limit 1024 --continue-at - --output $partial $Url
            $downloadCode = $LASTEXITCODE
            if ((Test-Path -LiteralPath $partial) -and (Get-Item -LiteralPath $partial).Length -eq $Length) {
                break
            }
            if ($attempt -eq 4) {
                throw "下载暂时失败，已保留进度。请检查网络后重试。curl $downloadCode。$Path"
            }
            Start-Sleep -Seconds ($attempt * 3)
        }
    }
    if ((Get-Item -LiteralPath $partial).Length -ne $Length -or (Get-FileHash -LiteralPath $partial).Hash -ne $Sha256) {
        throw "下载文件未通过 SHA-256 校验，请移走后重试。$partial"
    }
    Move-Item -LiteralPath $partial -Destination $Path
}

$release = 'https://github.com/ggml-org/llama.cpp/releases/download/b13056'
if ($Cpu) {
    $archiveName = 'llama-b13056-bin-win-cpu-x64.zip'
    $engineFolder = 'llama-b13056-cpu'
    $archiveLength = 25635717
    $archiveSha = '9cbd45d376128061f586b3c84b964ea85161a956607d4d6297f94b2780451a09'
} else {
    $archiveName = 'llama-b13056-bin-win-vulkan-x64.zip'
    $engineFolder = 'llama-b13056-vulkan'
    $archiveLength = 38717198
    $archiveSha = 'c969971b327c8d7b64f28a7d685fda22a94edaeb67e2710d5ff70937adcb20c5'
}

$lockPath = Join-Path $RuntimeDirectory '.setup.lock'
try {
    $setupLock = [IO.File]::Open($lockPath, 'OpenOrCreate', 'Write', 'None')
} catch [IO.IOException] {
    throw "同一目录中已有下载在运行。$RuntimeDirectory"
}
try {
    $engine = Join-Path $RuntimeDirectory $engineFolder
    if (-not (Test-Path -LiteralPath (Join-Path $engine 'llama-server.exe') -PathType Leaf)) {
        $archive = Join-Path $RuntimeDirectory $archiveName
        Install-VerifiedFile "$release/$archiveName" $archive $archiveLength $archiveSha
        Expand-Archive -LiteralPath $archive -DestinationPath $engine -Force
    }

    $modelName = 'Qwen3.5-4B-Q4_K_M.gguf'
    $model = Join-Path $RuntimeDirectory $modelName
    $revision = '8d43d974efc48399cb58957ad49c8b26bf5a109c'
    $modelSource = "https://huggingface.co/ggml-org/Qwen3.5-4B-GGUF/resolve/$revision/$modelName"
    Install-VerifiedFile $modelSource $model 3032091584 '217002fa8008ef4fc6d548353a3aebef055a96e6ff8e0e2c0953ef8254a89c14'
    Write-Host "本机模型文件已校验。$RuntimeDirectory"
} finally {
    $setupLock.Dispose()
}
