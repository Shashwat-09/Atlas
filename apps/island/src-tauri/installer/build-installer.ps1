<#
.SYNOPSIS
  Build "Atlas Setup <version>.exe": a per-user Windows installer (NSIS, through Tauri's bundler).

.DESCRIPTION
  1. Stages what the installer carries next to Atlas.exe (installer\stage, not in git):
       core\    the Python core's source (buddy\, pyproject.toml, uv.lock), no caches
       models\  the small models: voice detection (silero) and the wake word (kws), about 20 MB
       bin\     uv.exe, pinned to -UvVersion and checked against its published SHA-256
       apps\    the web app the core serves to the phone, and the Chrome extension
       atlas-install.json   marks the folder as an installed copy (install.rs reads it)
  2. Runs `tauri build` with tauri.atlas.conf.json (product Atlas, publisher Codify Labs, the Atlas icon).
  3. Copies the result to -OutDir as "Atlas Setup <version>.exe".

  On first run the app downloads Python 3.12, the locked libraries (the GPU extra when nvidia-smi
  finds an NVIDIA GPU) and the big models into %LOCALAPPDATA%\AtlasData\runtime.

.EXAMPLE
  powershell -ExecutionPolicy Bypass -File apps\island\src-tauri\installer\build-installer.ps1
#>
param(
  [string]$Version = "",
  [string]$OutDir = "",
  [string]$UvVersion = "0.11.24",
  # Where to take the small models from; downloaded with buddy.models when they aren't there.
  [string]$ModelsDir = ""
)

$ErrorActionPreference = "Stop"
$Installer = $PSScriptRoot
$SrcTauri = Split-Path $Installer -Parent
$Island = Split-Path $SrcTauri -Parent
$Repo = Split-Path (Split-Path $Island -Parent) -Parent
$Core = Join-Path $Repo "core"
$Stage = Join-Path $Installer "stage"
$Cache = Join-Path $Installer "cache"
if (-not $OutDir) { $OutDir = Join-Path $Repo ".buddy-requests\installer" }
if (-not $ModelsDir) { $ModelsDir = if ($env:BUDDY_MODELS_DIR) { $env:BUDDY_MODELS_DIR } else { Join-Path $Core "models" } }
if (-not $Version) { $Version = (Get-Content (Join-Path $SrcTauri "tauri.conf.json") -Raw | ConvertFrom-Json).version }
$Kws = "sherpa-onnx-kws-zipformer-gigaspeech-3.3M-2024-01-01"

function Step($text) { Write-Host "== $text" -ForegroundColor Cyan }

# ------------------------------------------------------------------ stage
Step "Staging into $Stage"
if (Test-Path $Stage) { Remove-Item -Recurse -Force $Stage }
New-Item -ItemType Directory -Force $Stage, $Cache | Out-Null

# core: the source only (robocopy exit codes under 8 mean success)
$coreOut = Join-Path $Stage "core"
robocopy (Join-Path $Core "buddy") (Join-Path $coreOut "buddy") /E /XD __pycache__ /XF *.pyc *.pyo /NFL /NDL /NJH /NJS /NP | Out-Null
if ($LASTEXITCODE -ge 8) { throw "copying the core failed ($LASTEXITCODE)" }
foreach ($f in "pyproject.toml", "uv.lock") { Copy-Item (Join-Path $Core $f) $coreOut }
if (Test-Path (Join-Path $Core ".python-version")) { Copy-Item (Join-Path $Core ".python-version") $coreOut }

# small models
$modelsOut = Join-Path $Stage "models"
New-Item -ItemType Directory -Force $modelsOut | Out-Null
if (-not ((Test-Path (Join-Path $ModelsDir "silero_vad.onnx")) -and (Test-Path (Join-Path $ModelsDir "$Kws\tokens.txt")))) {
  Step "Downloading the small models"
  $ModelsDir = Join-Path $Cache "models"
  $env:BUDDY_MODELS_DIR = $ModelsDir
  Push-Location $Core
  try { uv run python -m buddy.models; if ($LASTEXITCODE) { throw "buddy.models failed" } } finally { Pop-Location }
}
Copy-Item (Join-Path $ModelsDir "silero_vad.onnx") $modelsOut
robocopy (Join-Path $ModelsDir $Kws) (Join-Path $modelsOut $Kws) /E /NFL /NDL /NJH /NJS /NP | Out-Null
if ($LASTEXITCODE -ge 8) { throw "copying the wake word model failed ($LASTEXITCODE)" }

# uv, pinned and checked
$uvZip = Join-Path $Cache "uv-$UvVersion.zip"
$uvBase = "https://github.com/astral-sh/uv/releases/download/$UvVersion/uv-x86_64-pc-windows-msvc.zip"
if (-not (Test-Path $uvZip)) {
  Step "Downloading uv $UvVersion"
  Invoke-WebRequest $uvBase -OutFile "$uvZip.part" -UseBasicParsing
  Move-Item -Force "$uvZip.part" $uvZip
}
if (-not (Test-Path "$uvZip.sha256")) {
  Invoke-WebRequest "$uvBase.sha256" -OutFile "$uvZip.sha256.part" -UseBasicParsing
  Move-Item -Force "$uvZip.sha256.part" "$uvZip.sha256"
}
$want = ((Get-Content "$uvZip.sha256" -Raw).Trim() -split "\s+")[0].ToLower()
$have = (Get-FileHash $uvZip -Algorithm SHA256).Hash.ToLower()
if ($want -ne $have) { Remove-Item $uvZip; throw "uv download doesn't match its SHA-256 ($have, expected $want)" }
$uvTmp = Join-Path $Cache "uv-$UvVersion"
if (Test-Path $uvTmp) { Remove-Item -Recurse -Force $uvTmp }
Expand-Archive $uvZip $uvTmp
New-Item -ItemType Directory -Force (Join-Path $Stage "bin") | Out-Null
Copy-Item (Get-ChildItem $uvTmp -Recurse -Filter uv.exe | Select-Object -First 1).FullName (Join-Path $Stage "bin\uv.exe")

# web app (phone) and the Chrome extension, where the core looks for them (config.PHONE_DIST)
Step "Building the web app"
Push-Location $Island
try { npm run build; if ($LASTEXITCODE) { throw "npm run build failed" } } finally { Pop-Location }
robocopy (Join-Path $Island "dist") (Join-Path $Stage "apps\island\dist") /E /NFL /NDL /NJH /NJS /NP | Out-Null
if ($LASTEXITCODE -ge 8) { throw "copying the web app failed ($LASTEXITCODE)" }
$ext = Join-Path $Repo "apps\chrome-extension"
if (Test-Path $ext) {
  robocopy $ext (Join-Path $Stage "apps\chrome-extension") /E /NFL /NDL /NJH /NJS /NP | Out-Null
  if ($LASTEXITCODE -ge 8) { throw "copying the extension failed ($LASTEXITCODE)" }
}

# the marker
$manifest = [ordered]@{
  product     = "Atlas"
  version     = $Version
  python      = "3.12"
  uv          = $UvVersion
  whisper_gpu = "large-v3-turbo"
  whisper_cpu = "small"
}
[IO.File]::WriteAllText((Join-Path $Stage "atlas-install.json"), ($manifest | ConvertTo-Json))

# ------------------------------------------------------------------ build
Step "Building Atlas $Version"
$versionConf = Join-Path $Cache "version.conf.json"
[IO.File]::WriteAllText($versionConf, (@{ version = $Version } | ConvertTo-Json))
# A Cargo target folder of its own: the dev notch runs from target\release\buddy-island.exe, and an
# installer build there would relink (or, with mainBinaryName, rename) the exe of a notch that is running.
$Target = Join-Path $Cache "target"
$oldTarget = $env:CARGO_TARGET_DIR
$env:CARGO_TARGET_DIR = $Target
Push-Location $Island
try {
  npx tauri build --bundles nsis --config src-tauri/tauri.atlas.conf.json --config $versionConf
  if ($LASTEXITCODE) { throw "tauri build failed" }
} finally { Pop-Location; $env:CARGO_TARGET_DIR = $oldTarget }

# tauri build copies the resources next to the built Atlas.exe; remove them so an exe there
# isn't mistaken for an installed copy.
$rel = Join-Path $Target "release"
foreach ($r in "core", "models", "bin", "apps", "atlas-install.json") {
  $p = Join-Path $rel $r
  if (Test-Path $p) { Remove-Item -Recurse -Force $p }
}

$built = Get-ChildItem (Join-Path $rel "bundle\nsis") -Filter "Atlas_$($Version)_*setup.exe" | Select-Object -First 1
if (-not $built) { throw "the installer wasn't made" }
New-Item -ItemType Directory -Force $OutDir | Out-Null
$out = Join-Path $OutDir "Atlas Setup $Version.exe"
Copy-Item -Force $built.FullName $out
$size = [math]::Round((Get-Item $out).Length / 1MB, 1)
$hash = (Get-FileHash $out -Algorithm SHA256).Hash
Step "Done: $out ($size MB)"
Write-Host "SHA-256 $hash"
