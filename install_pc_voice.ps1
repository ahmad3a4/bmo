# Sets up BMO's Arabic voice on your Windows PC, so it has no usage limit.
#
# It runs Fish Audio's open S2-Pro model locally (s2.cpp, compressed to fit an
# 8 GB graphics card), listens on port 3030, and starts again at every login.
# BMO sends it each Arabic sentence; when the PC is off BMO uses Fish cloud.
#
# Run ONCE, in PowerShell as Administrator (needed for the firewall rule):
#   .\install_pc_voice.ps1
# If the ready-made build fails on your card, run it again with -Build to
# compile it for your GPU (installs Visual Studio Build Tools, CUDA, CMake, Git):
#   .\install_pc_voice.ps1 -Build
#
# If PowerShell blocks the script:  Set-ExecutionPolicy -Scope CurrentUser RemoteSigned
#
# The S2-Pro model and s2.cpp are under the Fish Audio Research License:
# research and non-commercial use only.

param(
    [string]$PiAddress = "192.168.100.22",   # only BMO may use the voice server
    [string]$Quant     = "q4_k_m",           # q4_k_m (3.6 GB) fits 8 GB best; q6_k (4.5 GB) is a bit better
    [int]   $Port      = 3030,
    [string]$Dir       = "C:\BMO\s2",
    [switch]$Build
)

$ErrorActionPreference = "Stop"
$ProgressPreference    = "SilentlyContinue"   # makes Invoke-WebRequest much faster

$ZipUrl    = "https://github.com/Dartolomey/s2.cpp/releases/download/v0.1.0/s2-0.1.0-win64-cuda.zip"
$ZipSha256 = "b545bf9f1c5e4b7925c60c927ae5071c06fd9400b4745c1d9b126ba7f7ac7293"
$ModelUrl  = "https://huggingface.co/rodrigomt/s2-pro-gguf/resolve/main/s2-pro-$Quant.gguf"
$ModelPath = Join-Path $Dir "s2-pro-$Quant.gguf"
$TaskName  = "BMO Voice Server"

function Step($n, $msg) { Write-Host "[$n/6] $msg" -ForegroundColor Green }
function Fail($msg)     { Write-Host "ERROR: $msg" -ForegroundColor Red; exit 1 }

$admin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()
         ).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
if (-not $admin) { Fail "Run PowerShell as Administrator (right-click > Run as administrator)." }

# 1. NVIDIA driver
if (-not (Get-Command nvidia-smi -ErrorAction SilentlyContinue)) {
    Fail "nvidia-smi not found. Install the latest NVIDIA driver first."
}
$gpu = (& nvidia-smi --query-gpu=name,memory.total --format=csv,noheader) -join "; "
Step 1 "GPU: $gpu"
New-Item -ItemType Directory -Force -Path $Dir | Out-Null

# 2. The s2.cpp engine
$Exe = Join-Path $Dir "s2.exe"
if ($Build) {
    Step 2 "Building s2.cpp for this GPU (takes a while)..."
    foreach ($id in @("Git.Git", "Kitware.CMake", "Nvidia.CUDA")) {
        winget install --id $id -e --accept-package-agreements --accept-source-agreements --silent
    }
    winget install --id Microsoft.VisualStudio.2022.BuildTools -e --silent `
        --accept-package-agreements --accept-source-agreements `
        --override "--wait --quiet --add Microsoft.VisualStudio.Workload.VCTools --includeRecommended"
    $env:Path = [Environment]::GetEnvironmentVariable("Path", "Machine") + ";" +
                [Environment]::GetEnvironmentVariable("Path", "User")
    $Src = Join-Path $Dir "src"
    if (-not (Test-Path $Src)) { git clone https://github.com/Dartolomey/s2.cpp $Src }
    $cc = (& nvidia-smi --query-gpu=compute_cap --format=csv,noheader | Select-Object -First 1).Trim() -replace '\.', ''
    Push-Location $Src
    & .\build.ps1 -Architectures $cc
    Pop-Location
    $built = Get-ChildItem -Path $Src -Recurse -Filter s2.exe | Select-Object -First 1
    if (-not $built) { Fail "Build finished but s2.exe wasn't found under $Src." }
    Copy-Item (Join-Path $built.DirectoryName "*") $Dir -Recurse -Force
    $tok = Get-ChildItem -Path $Src -Recurse -Filter tokenizer.json | Select-Object -First 1
    if ($tok -and -not (Test-Path (Join-Path $Dir "tokenizer.json"))) { Copy-Item $tok.FullName $Dir }
} elseif (-not (Test-Path $Exe)) {
    Step 2 "Downloading s2.cpp (453 MB)..."
    $Zip = Join-Path $Dir "s2.zip"
    Invoke-WebRequest $ZipUrl -OutFile $Zip
    $sha = (Get-FileHash $Zip -Algorithm SHA256).Hash.ToLower()
    if ($sha -ne $ZipSha256) { Remove-Item $Zip; Fail "Download checksum doesn't match ($sha). Not using it." }
    Expand-Archive $Zip -DestinationPath $Dir -Force
    Remove-Item $Zip
    $inner = Get-ChildItem -Path $Dir -Recurse -Filter s2.exe | Select-Object -First 1
    if ($inner -and $inner.DirectoryName -ne $Dir) { Copy-Item (Join-Path $inner.DirectoryName "*") $Dir -Recurse -Force }
} else {
    Step 2 "s2.cpp already installed."
}
if (-not (Test-Path $Exe)) { Fail "s2.exe is missing from $Dir." }

# 3. The model
if (-not (Test-Path $ModelPath)) {
    Step 3 "Downloading S2-Pro $Quant from Hugging Face (several GB)..."
    Invoke-WebRequest $ModelUrl -OutFile "$ModelPath.part"
    Move-Item "$ModelPath.part" $ModelPath -Force
} else {
    Step 3 "Model already downloaded."
}

# 4. A short test on the GPU
Step 4 "Testing a short sentence on the GPU..."
$Test = Join-Path $Dir "test.wav"
Remove-Item $Test -ErrorAction SilentlyContinue
Push-Location $Dir
& $Exe --model $ModelPath --text "Hello, I am BMO." --output $Test 2>&1 | Tee-Object -FilePath (Join-Path $Dir "test_log.txt") | Out-Host
Pop-Location
if (-not (Test-Path $Test) -or (Get-Item $Test).Length -lt 10000) {
    Write-Host ""
    Write-Host "The test made no audio. The ready-made build targets newer cards (RTX 40/50);" -ForegroundColor Yellow
    Write-Host "an RTX 30 card usually needs its own build. Run:  .\install_pc_voice.ps1 -Build" -ForegroundColor Yellow
    Write-Host "Details: $(Join-Path $Dir 'test_log.txt')"
    exit 1
}
Write-Host "    OK: $Test (play it to hear the default voice)"

# 5. Firewall: only BMO's Pi may connect
Remove-NetFirewallRule -DisplayName $TaskName -ErrorAction SilentlyContinue
New-NetFirewallRule -DisplayName $TaskName -Direction Inbound -Protocol TCP -LocalPort $Port `
    -RemoteAddress $PiAddress -Action Allow -Profile Any | Out-Null
Step 5 "Firewall opened on port $Port for $PiAddress only."

# 6. Start at login, restart if it crashes
$LogPath  = Join-Path $Dir "server_log.txt"
$Inner    = "& '$Exe' --model '$ModelPath' --server --host 0.0.0.0 --port $Port *>> '$LogPath'"
$Action   = New-ScheduledTaskAction -Execute "powershell.exe" `
              -Argument "-NoProfile -WindowStyle Hidden -Command `"$Inner`"" -WorkingDirectory $Dir
$Trigger  = New-ScheduledTaskTrigger -AtLogOn
$Settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
              -StartWhenAvailable -ExecutionTimeLimit 0 -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 1)
$User     = (Get-CimInstance Win32_ComputerSystem).UserName   # the logged-in user, even when elevated
$Principal = New-ScheduledTaskPrincipal -UserId $User -LogonType Interactive -RunLevel Limited
Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false -ErrorAction SilentlyContinue
Register-ScheduledTask -TaskName $TaskName -Action $Action -Trigger $Trigger -Settings $Settings `
    -Principal $Principal -Description "BMO's Arabic voice (Fish S2-Pro via s2.cpp) on port $Port." | Out-Null
Start-ScheduledTask -TaskName $TaskName
Step 6 "Voice server started, and set to start at every login."

Write-Host ""
Write-Host "Done. BMO will use this PC for Arabic whenever it's on." -ForegroundColor Cyan
Write-Host "Server log: $LogPath"
