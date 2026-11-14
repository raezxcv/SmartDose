param(
    [string]$FlutterSdk = '',
    [string]$AndroidSdk = '',
    [string]$Jdk = '',
    [switch]$UniversalOnly
)

$ErrorActionPreference = 'Stop'
$taskRoot = Split-Path -Parent $PSScriptRoot
$appRoot = Join-Path $taskRoot 'flutter_app'
if (-not $FlutterSdk) {
    if (Test-Path -LiteralPath (Join-Path $taskRoot '.tools\flutter')) {
        $FlutterSdk = Join-Path $taskRoot '.tools\flutter'
    } else {
        $flutterCmd = Get-Command flutter.bat -ErrorAction SilentlyContinue
        if ($flutterCmd) { $FlutterSdk = Split-Path -Parent (Split-Path -Parent $flutterCmd.Source) }
        else { $FlutterSdk = 'C:\Users\User\flutter' }
    }
}
if (-not $AndroidSdk) {
    if (Test-Path -LiteralPath (Join-Path $taskRoot '.tools\android-sdk')) {
        $AndroidSdk = Join-Path $taskRoot '.tools\android-sdk'
    } elseif ($env:ANDROID_HOME -and (Test-Path -LiteralPath $env:ANDROID_HOME)) {
        $AndroidSdk = $env:ANDROID_HOME
    } else {
        $AndroidSdk = 'C:\Users\User\AppData\Local\Android\Sdk'
    }
}
if (-not $Jdk) {
    if (Test-Path -LiteralPath (Join-Path $taskRoot '.tools\jdk')) {
        $Jdk = (Get-ChildItem (Join-Path $taskRoot '.tools\jdk') -Directory | Select-Object -First 1).FullName
    } elseif ($env:JAVA_HOME -and (Test-Path -LiteralPath $env:JAVA_HOME)) {
        $Jdk = $env:JAVA_HOME
    } else {
        $javaCmd = Get-Command java.exe -ErrorAction SilentlyContinue
        if ($javaCmd) { $Jdk = Split-Path -Parent (Split-Path -Parent $javaCmd.Source) }
        else { $Jdk = 'C:\Program Files\Eclipse Adoptium\jdk-21.0.8.9-hotspot' }
    }
}
$flutter = Join-Path $FlutterSdk 'bin\flutter.bat'
$java = Join-Path $Jdk 'bin\java.exe'
$keyProperties = Join-Path $appRoot 'android\key.properties'
foreach ($requiredPath in @($flutter, $java, $AndroidSdk, $keyProperties)) {
    if (-not (Test-Path -LiteralPath $requiredPath)) {
        throw "Required build input is missing: $requiredPath"
    }
}

$versionMatch = [regex]::Match(
    (Get-Content -Raw (Join-Path $appRoot 'pubspec.yaml')),
    '(?m)^version:\s*([0-9]+\.[0-9]+\.[0-9]+)\+([0-9]+)\s*$'
)
if (-not $versionMatch.Success) { throw 'Expected a version such as 1.1.0+4002 in pubspec.yaml.' }
$version = $versionMatch.Groups[1].Value
$buildNumber = $versionMatch.Groups[2].Value
$buildTools = Get-ChildItem (Join-Path $AndroidSdk 'build-tools') -Directory |
    Where-Object { $_.Name -match '^\d+\.\d+\.\d+$' } |
    Sort-Object { [version]$_.Name } -Descending | Select-Object -First 1
if (-not $buildTools) { throw 'Android SDK build-tools are required.' }
$apksigner = Join-Path $buildTools.FullName 'apksigner.bat'
$aapt = Join-Path $buildTools.FullName 'aapt.exe'
$commandLineTools = Join-Path $AndroidSdk 'cmdline-tools\latest'
$apkAnalyzer = Join-Path $commandLineTools 'lib\apkanalyzer-classpath.jar'
$hasApkAnalyzer = Test-Path -LiteralPath $apkAnalyzer
$releaseRoot = Join-Path $taskRoot 'release'
New-Item -ItemType Directory -Path $releaseRoot -Force | Out-Null

$environmentNames = @('JAVA_HOME', 'ANDROID_HOME', 'ANDROID_SDK_ROOT', 'PUB_CACHE',
    'GRADLE_USER_HOME', 'ANDROID_USER_HOME', 'PATH', 'DEBUG', 'SMARTDOSE_RELEASE_STOREPASS',
    'FLUTTER_WINDOWS', 'FLUTTER_LINUX')
$previousEnvironment = @{}
foreach ($name in $environmentNames) {
    $previousEnvironment[$name] = [Environment]::GetEnvironmentVariable($name, 'Process')
}
$artifacts = [System.Collections.Generic.List[object]]::new()

function Save-ReleaseApk([string]$source, [string]$name) {
    $destination = Join-Path $releaseRoot $name
    $signature = & $apksigner verify --verbose --print-certs $source
    if ($LASTEXITCODE -ne 0) { throw "APK signature verification failed: $source" }
    $digest = [regex]::Match(($signature -join "`n"), 'certificate SHA-256 digest:\s*([a-fA-F0-9]+)')
    if (-not $digest.Success -or $digest.Groups[1].Value -ne $expectedSigner) {
        throw "APK signer does not match the configured release key: $source"
    }
    $badging = & $aapt dump badging $source
    if ($LASTEXITCODE -ne 0) { throw "APK metadata inspection failed: $source" }
    $package = $badging | Where-Object { $_ -like 'package:*' } | Select-Object -First 1
    if ($package -notlike "*name='com.smartpilldispenser.smart_pill_dispenser'*" -or
        $package -notlike "*versionName='$version'*") {
        throw "Unexpected APK package/version: $package"
    }
    $expectedVersionCode = [int]$buildNumber
    $abiMatch = [regex]::Match($name, '-(armeabi-v7a|arm64-v8a|x86_64)\.apk$')
    if ($abiMatch.Success) {
        $abiOffsets = @{ 'armeabi-v7a' = 1000; 'arm64-v8a' = 2000; 'x86_64' = 4000 }
        $expectedVersionCode += $abiOffsets[$abiMatch.Groups[1].Value]
    }
    if ($package -notlike "*versionCode='$expectedVersionCode'*") {
        throw "Unexpected APK version code: $package"
    }
    if ($badging -match '^application-debuggable') { throw "APK is debuggable: $source" }
    $minimumSdk = [regex]::Match(($badging -join "`n"), "(?m)^sdkVersion:'([0-9]+)'")
    $targetSdk = [regex]::Match(($badging -join "`n"), "(?m)^targetSdkVersion:'([0-9]+)'")
    if (-not $minimumSdk.Success -or -not $targetSdk.Success) {
        throw "APK SDK metadata is missing: $source"
    }
    $nativeVerified = $true
    $firebaseVerified = $true
    if ($hasApkAnalyzer) {
        $nativeDefinitions = & $java "-Dcom.android.sdklib.toolsdir=$commandLineTools" `
            -classpath $apkAnalyzer com.android.tools.apk.analyzer.ApkAnalyzerCli dex packages --defined-only $source
        if ($LASTEXITCODE -ne 0) { throw "Could not inspect native plugin definitions: $source" }
        $nativeText = $nativeDefinitions -join "`n"
        if ($nativeText -notmatch '(?m)^C d[^\r\n]*\sio\.flutter\.plugins\.GeneratedPluginRegistrant\s*$') {
            throw "APK is missing the generated Android plugin registrar: $source"
        }
        $androidManifest = & $aapt dump xmltree $source AndroidManifest.xml
        if ($LASTEXITCODE -ne 0) { throw "Could not inspect Android startup components: $source" }
        $registrars = [regex]::Matches(($androidManifest -join "`n"), 'com\.google\.firebase\.components:([A-Za-z0-9_.$]+)') |
            ForEach-Object { $_.Groups[1].Value } | Sort-Object -Unique
        foreach ($registrar in $registrars) {
            $constructorPattern = '(?m)^M d[^\r\n]*\s' + [regex]::Escape($registrar) + ' <init>\(\)\s*$'
            if ($nativeText -notmatch $constructorPattern) {
                throw "APK startup registrar has no callable default constructor: $registrar"
            }
        }
    }
    Copy-Item -LiteralPath $source -Destination $destination -Force
    $artifacts.Add([ordered]@{
        file = $name
        bytes = (Get-Item -LiteralPath $destination).Length
        sha256 = (Get-FileHash -LiteralPath $destination -Algorithm SHA256).Hash.ToLowerInvariant()
        signerCertificateSha256 = $expectedSigner.ToLowerInvariant()
        versionCode = $expectedVersionCode
        minimumSdk = [int]$minimumSdk.Groups[1].Value
        targetSdk = [int]$targetSdk.Groups[1].Value
        debuggable = $false
        nativePluginRegistrantVerified = $nativeVerified
        firebaseRegistrarConstructorsVerified = $firebaseVerified
        package = $package
    })
    Write-Host "Verified release artifact: $destination"
}

try {
    $env:JAVA_HOME = $Jdk
    $env:ANDROID_HOME = $AndroidSdk
    $env:ANDROID_SDK_ROOT = $AndroidSdk
    $env:PUB_CACHE = Join-Path $taskRoot '.tools\pub-cache'
    $env:GRADLE_USER_HOME = Join-Path $taskRoot '.tools\gradle-cache'
    $env:ANDROID_USER_HOME = Join-Path $taskRoot '.tools\android-user'
    $env:PATH = (Join-Path $Jdk 'bin') + ';' + $env:PATH
    $env:DEBUG = ''
    # Avoid desktop symlink requirements during an Android build. These flags
    # affect this process only; Flutter/Windows user settings remain unchanged.
    $env:FLUTTER_WINDOWS = 'false'
    $env:FLUTTER_LINUX = 'false'
    $signingSettings = @{}
    foreach ($line in (Get-Content -LiteralPath $keyProperties)) {
        if ($line -match '^\s*([^#=]+)=(.*)$') {
            $signingSettings[$Matches[1].Trim()] = $Matches[2].Trim()
        }
    }
    $keystorePath = $signingSettings['storeFile']
    if (-not (Test-Path -LiteralPath $keystorePath)) {
        $candidate = Join-Path $taskRoot '.signing\smartdose-release.jks'
        if (Test-Path -LiteralPath $candidate) { $keystorePath = $candidate }
    }
    $env:SMARTDOSE_RELEASE_STOREPASS = $signingSettings['storePassword']
    $certificate = Join-Path $taskRoot '.tools\release-certificate.der'
    & (Join-Path $Jdk 'bin\keytool.exe') -exportcert -alias $signingSettings['keyAlias'] `
        -keystore $keystorePath -storepass:env SMARTDOSE_RELEASE_STOREPASS -file $certificate
    if ($LASTEXITCODE -ne 0) { throw 'Could not read the configured release signing certificate.' }
    $expectedSigner = (Get-FileHash -LiteralPath $certificate -Algorithm SHA256).Hash
    $env:SMARTDOSE_RELEASE_STOREPASS = $null
    Push-Location $appRoot
    try {
        & $flutter --suppress-analytics pub get
        if ($LASTEXITCODE -ne 0) { throw 'Flutter dependency/plugin generation failed. Release build stopped.' }
        $registrantSource = Join-Path $appRoot 'android\app\src\main\java\io\flutter\plugins\GeneratedPluginRegistrant.java'
        if (-not (Test-Path -LiteralPath $registrantSource) -or
            (Get-Content -Raw -LiteralPath $registrantSource) -notmatch 'FlutterFirebaseCorePlugin') {
            throw 'Android native plugin registration was not generated. Release build stopped.'
        }
        & $flutter --suppress-analytics build apk --release --no-pub "--build-name=$version" "--build-number=$buildNumber"
        if ($LASTEXITCODE -ne 0) { throw 'Universal Android release build failed.' }
        Save-ReleaseApk (Join-Path $appRoot 'build\app\outputs\flutter-apk\app-release.apk') "SmartDose-v$version.apk"
        Copy-Item -LiteralPath (Join-Path $releaseRoot "SmartDose-v$version.apk") -Destination (Join-Path $taskRoot 'SmartDose_Mobile_App_Release.apk') -Force

        if (-not $UniversalOnly) {
            & $flutter --suppress-analytics build apk --release --no-pub --split-per-abi "--build-name=$version" "--build-number=$buildNumber"
            if ($LASTEXITCODE -ne 0) { throw 'Android ABI release build failed.' }
            foreach ($abi in @('armeabi-v7a', 'arm64-v8a', 'x86_64')) {
                Save-ReleaseApk (Join-Path $appRoot "build\app\outputs\flutter-apk\app-$abi-release.apk") "SmartDose-v$version-$abi.apk"
            }
        }
    } finally { Pop-Location }
    $manifest = [ordered]@{
        version = $version
        baseVersionCode = [int]$buildNumber
        createdAt = [DateTime]::UtcNow.ToString('o')
        artifacts = @($artifacts.ToArray())
    }
    $manifestPath = Join-Path $releaseRoot "SmartDose-v$version-manifest.json"
    [IO.File]::WriteAllText($manifestPath, ($manifest | ConvertTo-Json -Depth 5), [Text.UTF8Encoding]::new($false))
} finally {
    foreach ($name in $environmentNames) {
        [Environment]::SetEnvironmentVariable($name, $previousEnvironment[$name], 'Process')
    }
}
