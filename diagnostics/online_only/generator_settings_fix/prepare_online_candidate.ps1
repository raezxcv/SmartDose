param([string]$SketchFolder = (Get-Location).Path)

# REVIEW/TEST ONLY. Never uploads, erases flash, contacts devices, or prints settings.
# The generated sketch retains normal dispense and scheduler behavior.
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$Utf8 = New-Object System.Text.UTF8Encoding($false)
$PatchSha256 = 'bc63c310bd6570e2d124b4f498f1417462fc1ab0c46e42d29a394dffe12e811a'
$MutableMacros = @('SMARTDOSE_PI_GATEWAY_IPV4', 'SMARTDOSE_WIFI_SSID',
  'SMARTDOSE_WIFI_PASSWORD', 'SMARTDOSE_FIREBASE_API_KEY',
  'SMARTDOSE_DEVICE_EMAIL', 'SMARTDOSE_DEVICE_PASSWORD',
  'SMARTDOSE_PI_GATEWAY_TLS_NAME', 'SMARTDOSE_PI_GATEWAY_KEY_HEX')

function Get-TextSha256([string]$Value) {
  $sha = [System.Security.Cryptography.SHA256]::Create()
  try { return ([BitConverter]::ToString($sha.ComputeHash($Utf8.GetBytes($Value)))).Replace('-', '').ToLowerInvariant() }
  finally { $sha.Dispose() }
}
function Normalize-Sketch([string]$Value) {
  $normalized = $Value.Replace("`r`n", "`n").Replace("`r", "`n").TrimStart([char]0xFEFF)
  foreach ($name in $MutableMacros) {
    $pattern = '(?m)^([ \t]*#[ \t]*define[ \t]+' + [regex]::Escape($name) + '[ \t]+)"([^"\r\n]*)"([ \t]*(?://[^\r\n]*)?)$'
    $matches = [regex]::Matches($normalized, $pattern)
    if ($matches.Count -ne 1) { throw 'Required configuration line missing or ambiguous.' }
    $m = $matches[0]
    $value = $m.Groups[2].Value
    if ($name -eq 'SMARTDOSE_PI_GATEWAY_TLS_NAME' -and $value -cnotmatch '^(?:[A-Za-z0-9.-]{1,253})?$') { throw 'Invalid gateway TLS name fallback.' }
    if ($name -eq 'SMARTDOSE_PI_GATEWAY_KEY_HEX' -and $value -cnotmatch '^(?:[0-9A-Fa-f]{64})?$') { throw 'Invalid gateway key fallback.' }
    $replacement = $m.Groups[1].Value + '"<LOCAL_VALUE>"' + $m.Groups[3].Value
    $normalized = $normalized.Substring(0, $m.Index) + $replacement + $normalized.Substring($m.Index + $m.Length)
  }
  return $normalized
}

try {
  $sourceDir = [IO.Path]::GetFullPath($SketchFolder)
  $source = [IO.Path]::Combine($sourceDir, 'SmartDose_Pi_BoundedMemoryCandidate.ino')
  $header = [IO.Path]::Combine($sourceDir, 'SmartDoseGatewaySecrets.h')
  $patchPath = [IO.Path]::Combine($PSScriptRoot, 'online_patch.json')
  if (-not [IO.File]::Exists($source) -or -not [IO.File]::Exists($header) -or -not [IO.File]::Exists($patchPath)) {
    throw 'Required M2 sketch, settings file or patch is missing.'
  }
  if ((Get-FileHash -LiteralPath $patchPath -Algorithm SHA256).Hash.ToLowerInvariant() -ne $PatchSha256) {
    throw 'Patch fingerprint mismatch.'
  }
  $payload = [IO.File]::ReadAllText($patchPath, $Utf8) | ConvertFrom-Json
  if ($payload.schema -ne 7 -or $payload.patchBlocks.Count -ne 33) { throw 'Unexpected patch format.' }
  if ((Get-FileHash -LiteralPath $header -Algorithm SHA256).Hash.ToLowerInvariant() -ne $payload.expectedHeaderSha256) {
    throw 'Gateway settings differ from the reviewed baseline.'
  }
  $inputText = [IO.File]::ReadAllText($source, $Utf8).Replace("`r`n", "`n").Replace("`r", "`n").TrimStart([char]0xFEFF)
  if ((Get-TextSha256 (Normalize-Sketch $inputText)) -ne $payload.expectedBaseSha256) {
    throw 'M2 sketch differs from the reviewed baseline.'
  }
  $result = $inputText
  foreach ($block in $payload.patchBlocks) {
    $before = [string]$block.before; $after = [string]$block.after
    if (-not $before.Length) { throw 'Empty patch anchor.' }
    $pos = $result.IndexOf($before, [StringComparison]::Ordinal)
    if ($pos -lt 0 -or $result.IndexOf($before, $pos + $before.Length, [StringComparison]::Ordinal) -ge 0) {
      throw 'Patch anchor missing or ambiguous; no files changed.'
    }
    $result = $result.Substring(0, $pos) + $after + $result.Substring($pos + $before.Length)
  }
  if ((Get-TextSha256 (Normalize-Sketch $result)) -ne $payload.expectedCandidateSha256) {
    throw 'Candidate fingerprint mismatch; no files changed.'
  }
  $parent = [IO.Directory]::GetParent($sourceDir)
  if ($null -eq $parent) { throw 'Sketch folder has no parent.' }
  $target = [IO.Path]::Combine($parent.FullName, 'SmartDose_Pi_OnlineCandidate')
  if ([IO.Directory]::Exists($target) -or [IO.File]::Exists($target)) {
    throw 'Candidate folder already exists; it was not overwritten.'
  }
  [IO.Directory]::CreateDirectory($target) | Out-Null
  [IO.File]::WriteAllText([IO.Path]::Combine($target, 'SmartDose_Pi_OnlineCandidate.ino'), $result, $Utf8)
  [IO.File]::Copy($header, [IO.Path]::Combine($target, 'SmartDoseGatewaySecrets.h'), $false)
  Write-Output 'Review-only candidate prepared in a separate folder; no upload performed.'
  Write-Output 'NOT SAFE TO UPLOAD: scheduling, motion and emergency dispense remain enabled.'
} catch {
  Write-Output ('Preparation stopped: ' + $_.Exception.Message)
  exit 1
}
