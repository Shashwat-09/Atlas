# Makes Buddy's Android release key, once, outside the repo:
#   %USERPROFILE%\.buddy-android\buddy-release.jks      the key
#   %USERPROFILE%\.buddy-android\keystore.properties    its random password (read by app/build.gradle)
# Keep both safe and backed up: every update of the app must be signed with this same key,
# and /.well-known/assetlinks.json names its fingerprint. The password is never printed.
param([string]$Dir = (Join-Path $env:USERPROFILE ".buddy-android"))
$ErrorActionPreference = "Stop"

$store = Join-Path $Dir "buddy-release.jks"
$props = Join-Path $Dir "keystore.properties"
if (Test-Path $store) {
    Write-Host "A key already exists at $store - keeping it."
    exit 0
}
New-Item -ItemType Directory -Force $Dir | Out-Null

$bytes = New-Object byte[] 24
[Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($bytes)
$password = ([Convert]::ToBase64String($bytes)) -replace '[+/=]', 'x'

$keytool = "keytool"
if ($env:JAVA_HOME) { $keytool = Join-Path $env:JAVA_HOME "bin\keytool.exe" }

# The password goes through an environment variable so it never shows in a process list.
$env:BUDDY_KEYSTORE_PASSWORD = $password
try {
    & $keytool -genkeypair -keystore $store -storetype PKCS12 -alias buddy `
        -keyalg RSA -keysize 3072 -validity 10000 -dname "CN=Buddy, O=Buddy, C=IN" `
        -storepass:env BUDDY_KEYSTORE_PASSWORD -keypass:env BUDDY_KEYSTORE_PASSWORD | Out-Null
    if ($LASTEXITCODE -ne 0) { throw "keytool failed ($LASTEXITCODE)" }
} finally {
    Remove-Item Env:BUDDY_KEYSTORE_PASSWORD -ErrorAction SilentlyContinue
}

$storePath = $store -replace '\\', '/'
$text = "storeFile=$storePath`nstorePassword=$password`nkeyAlias=buddy`nkeyPassword=$password`n"
[IO.File]::WriteAllText($props, $text, (New-Object Text.UTF8Encoding $false))
Write-Host "Made the release key in $Dir (password saved in keystore.properties there)."
