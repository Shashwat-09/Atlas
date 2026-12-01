# Builds the signed Atlas APK (package in.buddy.app, kept so updates install over it), copies it to <repo>\.buddy-requests\Atlas.apk and rewrites
# apps\android\assetlinks.json from the APK's signing key. The phone gateway (core/buddy/gateway.py,
# never the core on 47600) serves both: /download/atlas.apk (and /download/buddy.apk, the old link) and /.well-known/assetlinks.json.
#   powershell -ExecutionPolicy Bypass -File apps\android\tools\build-apk.ps1
#   ... -Url https://other-name.ts.net/ -Mode webview
# -Url is the phone link from Settings > Phone, with no #..., ?... or user@ part (the build refuses
# those): anyone with the link can download the APK, so nothing secret may go into it.
param(
    [string]$Url,
    [ValidateSet("", "twa", "webview")][string]$Mode = "",
    [string]$OutDir
)
$ErrorActionPreference = "Stop"

$project = Split-Path -Parent $PSScriptRoot
$repo = (Resolve-Path (Join-Path $project "..\..")).Path

$sdk = $env:ANDROID_HOME
if (-not $sdk) { $sdk = $env:ANDROID_SDK_ROOT }
if (-not $sdk) { $sdk = Join-Path $env:LOCALAPPDATA "Android\Sdk" }
if (-not (Test-Path $sdk)) { throw "Android SDK not found. Set ANDROID_HOME (see apps\android\README.md)." }
$env:ANDROID_HOME = $sdk

$gradleArgs = @("assembleRelease", "--console=plain")
if ($Url) { $gradleArgs += "-PbuddyUrl=$Url" }
if ($Mode) { $gradleArgs += "-PbuddyMode=$Mode" }
Push-Location $project
try {
    & (Join-Path $project "gradlew.bat") @gradleArgs
    if ($LASTEXITCODE -ne 0) { throw "Gradle build failed ($LASTEXITCODE)" }
} finally {
    Pop-Location
}

$apk = Join-Path $project "app\build\outputs\apk\release\app-release.apk"
if (-not (Test-Path $apk)) {
    throw "No signed APK was made. Run tools\new-keystore.ps1 once, then build again."
}

$buildTools = Get-ChildItem (Join-Path $sdk "build-tools") -Directory |
    Sort-Object { [version]($_.Name -replace '[^0-9.].*$', '') } | Select-Object -Last 1
$apksigner = Join-Path $buildTools.FullName "apksigner.bat"
$aapt2 = Join-Path $buildTools.FullName "aapt2.exe"

& $apksigner verify $apk
if ($LASTEXITCODE -ne 0) { throw "The APK's signature does not verify." }
$certs = & $apksigner verify --print-certs $apk
$line = $certs | Where-Object { $_ -match 'Signer #1 certificate SHA-256 digest: ([0-9a-fA-F]{64})' } | Select-Object -First 1
if (-not $line) { throw "Could not read the signing certificate." }
$hex = ([regex]::Match($line, '([0-9a-fA-F]{64})')).Value.ToUpper()
$fingerprint = ($hex -split '(..)' | Where-Object { $_ }) -join ':'
$package = (& $aapt2 dump packagename $apk).Trim()

$json = @"
[
  {
    "relation": ["delegate_permission/common.handle_all_urls"],
    "target": {
      "namespace": "android_app",
      "package_name": "$package",
      "sha256_cert_fingerprints": ["$fingerprint"]
    }
  }
]
"@
$json = $json -replace "`r`n", "`n"
[IO.File]::WriteAllText((Join-Path $project "assetlinks.json"), "$json`n", (New-Object Text.UTF8Encoding $false))

if (-not $OutDir) { $OutDir = Join-Path $repo ".buddy-requests" }
New-Item -ItemType Directory -Force $OutDir | Out-Null
$out = Join-Path $OutDir "Atlas.apk"
Copy-Item $apk $out -Force
Write-Host "APK: $out"
Write-Host "Package: $package"
Write-Host "SHA-256: $fingerprint"
