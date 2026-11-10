param(
    [switch]$InstallDependencies,
    [string]$ArduinoCli,
    [string]$Fqbn = 'esp32:esp32:esp32'
)

$ErrorActionPreference = 'Stop'
$projectRoot = Split-Path -Parent $PSScriptRoot
$toolRoot = Join-Path $projectRoot '.tools'
$configPath = Join-Path $toolRoot 'arduino-cli.yaml'
$sketchPath = Join-Path $toolRoot 'sketch/SmartDose'
New-Item -ItemType Directory -Path $toolRoot, $sketchPath -Force | Out-Null

if (-not $ArduinoCli) {
    $ArduinoCli = Join-Path $toolRoot 'arduino-cli/arduino-cli.exe'
    if (-not (Test-Path -LiteralPath $ArduinoCli)) {
        $installedCli = Get-Command arduino-cli -ErrorAction SilentlyContinue
        if ($installedCli) { $ArduinoCli = $installedCli.Source }
        elseif ($InstallDependencies) {
            $archive = Join-Path $toolRoot 'arduino-cli.zip'
            Invoke-WebRequest -Uri 'https://downloads.arduino.cc/arduino-cli/arduino-cli_1.3.1_Windows_64bit.zip' -OutFile $archive
            Expand-Archive -LiteralPath $archive -DestinationPath (Split-Path -Parent $ArduinoCli) -Force
        }
        else { throw 'Arduino CLI is missing. Run this script with -InstallDependencies first.' }
    }
}

# Keep downloaded packages, libraries, and build files inside this project.
@"
directories:
  data: $toolRoot/arduino-data
  downloads: $toolRoot/arduino-downloads
  user: $toolRoot/arduino-user
board_manager:
  additional_urls:
    - https://espressif.github.io/arduino-esp32/package_esp32_index.json
"@ | Set-Content -LiteralPath $configPath -Encoding UTF8

function Invoke-Arduino {
    param([string[]]$Arguments)
    & $ArduinoCli --config-file $configPath @Arguments
    if ($LASTEXITCODE -ne 0) { throw "Arduino CLI failed with exit code $LASTEXITCODE." }
}

if ($InstallDependencies) {
    Invoke-Arduino -Arguments @('core', 'update-index')
    Invoke-Arduino -Arguments @('core', 'install', 'esp32:esp32@3.3.2')
    Invoke-Arduino -Arguments @('lib', 'install', 'ArduinoJson@6.21.5', 'RTClib@2.1.4', 'LiquidCrystal I2C@1.1.2', 'ESP32Servo@3.0.9', 'Adafruit BusIO@1.17.4')
}

# Remove only headers left by the earlier multi-file sketch staging process.
$resolvedSketchPath = (Resolve-Path -LiteralPath $sketchPath).Path
$expectedSketchPath = [System.IO.Path]::GetFullPath((Join-Path $projectRoot '.tools/sketch/SmartDose'))
if ($resolvedSketchPath -ne $expectedSketchPath -or
    ((Get-Item -LiteralPath $resolvedSketchPath).Attributes -band [System.IO.FileAttributes]::ReparsePoint)) {
    throw 'The staged sketch directory must remain inside this project at .tools/sketch/SmartDose.'
}

# Arduino requires the primary sketch filename to match its containing folder.
Copy-Item -LiteralPath (Join-Path $projectRoot 'SmartDose1.6.ino') -Destination (Join-Path $resolvedSketchPath 'SmartDose.ino') -Force
foreach ($obsoleteHeader in @('SmartDoseConfig.h', 'SmartDoseConfig.example.h', 'SmartDoseTrust.h')) {
    $obsoleteHeaderPath = [System.IO.Path]::GetFullPath((Join-Path $resolvedSketchPath $obsoleteHeader))
    if ([System.IO.Path]::GetDirectoryName($obsoleteHeaderPath) -ne $expectedSketchPath) {
        throw 'Refusing to remove a staged header outside .tools/sketch/SmartDose.'
    }
    if (Test-Path -LiteralPath $obsoleteHeaderPath -PathType Leaf) {
        Remove-Item -LiteralPath $obsoleteHeaderPath -Force
    }
}
Invoke-Arduino -Arguments @('compile', '--fqbn', $Fqbn, '--build-path', (Join-Path $toolRoot 'firmware-build'), $sketchPath)
