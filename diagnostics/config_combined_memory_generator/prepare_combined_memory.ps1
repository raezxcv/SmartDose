param([string]$SketchFolder = (Get-Location).Path)

# Derives a separate diagnostic from the on-site sketch. Never prints values.
# It does not upload firmware, erase flash, or issue device/network commands.
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$Utf8 = New-Object System.Text.UTF8Encoding($false)
$PatchSha256 = '99e6b33fd22488aa2b93b9488ce96327e45e116674232c3d86df64c17f2b8de3'
$MutableMacros = @('SMARTDOSE_PI_GATEWAY_IPV4', 'SMARTDOSE_WIFI_SSID',
  'SMARTDOSE_WIFI_PASSWORD', 'SMARTDOSE_FIREBASE_API_KEY',
  'SMARTDOSE_DEVICE_EMAIL', 'SMARTDOSE_DEVICE_PASSWORD')

function Get-TextSha256([string]$Value) {
  $sha = [System.Security.Cryptography.SHA256]::Create()
  try { return ([BitConverter]::ToString($sha.ComputeHash($Utf8.GetBytes($Value)))).Replace('-', '').ToLowerInvariant() }
  finally { $sha.Dispose() }
}

function Normalize-Sketch([string]$Value) {
  $normalized = $Value.Replace("`r`n", "`n").Replace("`r", "`n").TrimStart([char]0xFEFF)
  foreach ($name in $MutableMacros) {
    $pattern = '(?m)^([ \t]*#[ \t]*define[ \t]+' + [regex]::Escape($name) + '[ \t]+)"[^"\r\n]*"([ \t]*(?://[^\r\n]*)?)$'
    $matches = [regex]::Matches($normalized, $pattern)
    if ($matches.Count -ne 1) { throw 'Required configuration line missing or ambiguous.' }
    $m = $matches[0]
    $replacement = $m.Groups[1].Value + '"<LOCAL_VALUE>"' + $m.Groups[2].Value
    $normalized = $normalized.Substring(0, $m.Index) + $replacement + $normalized.Substring($m.Index + $m.Length)
  }
  return $normalized
}

try {
  $sourceDir = [IO.Path]::GetFullPath($SketchFolder)
  $source = [IO.Path]::Combine($sourceDir, 'SmartDose_Pi_ConfigProbeV2.ino')
  $header = [IO.Path]::Combine($sourceDir, 'SmartDoseGatewaySecrets.h')
  $patchPath = [IO.Path]::Combine($PSScriptRoot, 'combined_memory_patch.json')
  if (-not [IO.File]::Exists($source) -or -not [IO.File]::Exists($header) -or -not [IO.File]::Exists($patchPath)) {
    throw 'Required sketch, settings file or diagnostic patch is missing.'
  }
  if ((Get-FileHash -LiteralPath $patchPath -Algorithm SHA256).Hash.ToLowerInvariant() -ne $PatchSha256) {
    throw 'Diagnostic patch fingerprint mismatch.'
  }
  $payload = [IO.File]::ReadAllText($patchPath, $Utf8) | ConvertFrom-Json
  if ($payload.schema -ne 4 -or $payload.patchBlocks.Count -ne 9) { throw 'Unexpected diagnostic patch.' }
  if ((Get-FileHash -LiteralPath $header -Algorithm SHA256).Hash.ToLowerInvariant() -ne $payload.expectedHeaderSha256) {
    throw 'The gateway settings differ from the confirmed on-site settings; do not proceed.'
  }
  $inputText = [IO.File]::ReadAllText($source, $Utf8).Replace("`r`n", "`n").Replace("`r", "`n").TrimStart([char]0xFEFF)
  if ((Get-TextSha256 (Normalize-Sketch $inputText)) -ne $payload.expectedBaseSha256) {
    throw 'The source sketch differs from the reviewed v3.4.37 diagnostic baseline; do not proceed.'
  }
  $result = $inputText
  foreach ($block in $payload.patchBlocks) {
    $before = [string]$block.before
    $after = [string]$block.after
    if (-not $before.Length) { throw 'Invalid patch anchor.' }
    $pos = $result.IndexOf($before, [StringComparison]::Ordinal)
    if ($pos -lt 0 -or $result.IndexOf($before, $pos + $before.Length, [StringComparison]::Ordinal) -ge 0) {
      throw 'A patch anchor is missing or ambiguous; no files were changed.'
    }
    $result = $result.Substring(0, $pos) + $after + $result.Substring($pos + $before.Length)
  }
  if ((Get-TextSha256 (Normalize-Sketch $result)) -ne $payload.expectedProbeSha256) {
    throw 'Generated diagnostic fingerprint mismatch; no files were changed.'
  }
  $parent = [IO.Directory]::GetParent($sourceDir)
  if ($null -eq $parent) { throw 'Sketch folder has no parent folder.' }
  $target = [IO.Path]::Combine($parent.FullName, 'SmartDose_Pi_CombinedMemoryCandidate')
  if ([IO.Directory]::Exists($target) -or [IO.File]::Exists($target)) {
    throw 'Diagnostic folder already exists; it was not overwritten.'
  }
  [IO.Directory]::CreateDirectory($target) | Out-Null
  [IO.File]::WriteAllText([IO.Path]::Combine($target, 'SmartDose_Pi_CombinedMemoryCandidate.ino'), $result, $Utf8)
  [IO.File]::Copy($header, [IO.Path]::Combine($target, 'SmartDoseGatewaySecrets.h'), $false)
  Write-Output 'Diagnostic sketch prepared in a new SmartDose_Pi_CombinedMemoryCandidate folder.'
  Write-Output 'No upload was performed. This sketch retains normal scheduling and dispensing.'
} catch {
  Write-Output ('Diagnostic preparation stopped: ' + $_.Exception.Message)
  exit 1
}
