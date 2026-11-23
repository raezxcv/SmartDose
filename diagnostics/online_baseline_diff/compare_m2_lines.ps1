param([string]$SketchFolder = (Get-Location).Path)

# Read-only diagnostic. Reports line numbers and counts only; never prints or
# copies source, local configuration, headers, credential values, or hashes.
# It does not compile, upload, erase, contact devices, or modify the sketch.
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$Utf8 = New-Object System.Text.UTF8Encoding($false)
$ExpectedManifest = '1b4a1a2f8b1c2359413a91fdd196b69259547ad9f1ed31b13db6699d7dd98060'
$MutableMacros = @('SMARTDOSE_PI_GATEWAY_IPV4', 'SMARTDOSE_WIFI_SSID',
  'SMARTDOSE_WIFI_PASSWORD', 'SMARTDOSE_FIREBASE_API_KEY',
  'SMARTDOSE_DEVICE_EMAIL', 'SMARTDOSE_DEVICE_PASSWORD')

try {
  $sourcePath = [IO.Path]::Combine([IO.Path]::GetFullPath($SketchFolder), 'SmartDose_Pi_BoundedMemoryCandidate.ino')
  $manifestPath = [IO.Path]::Combine($PSScriptRoot, 'm2_line_hashes.json')
  if (-not [IO.File]::Exists($sourcePath) -or -not [IO.File]::Exists($manifestPath)) {
    throw 'Sketch or fingerprint manifest missing.'
  }
  if ((Get-FileHash -LiteralPath $manifestPath -Algorithm SHA256).Hash.ToLowerInvariant() -ne $ExpectedManifest) {
    throw 'Fingerprint manifest mismatch.'
  }
  if ((Get-Item -LiteralPath $sourcePath).Length -gt 1048576) { throw 'Sketch is too large to compare.' }
  $manifest = [IO.File]::ReadAllText($manifestPath, $Utf8) | ConvertFrom-Json
  if ($manifest.schema -ne 1 -or $manifest.count -ne $manifest.hashes.Count -or $manifest.count -gt 10000) {
    throw 'Fingerprint manifest is invalid.'
  }
  $text = [IO.File]::ReadAllText($sourcePath, $Utf8).Replace("`r`n", "`n").Replace("`r", "`n").TrimStart([char]0xFEFF)
  foreach ($name in $MutableMacros) {
    $pattern = '(?m)^([ \t]*#[ \t]*define[ \t]+' + [regex]::Escape($name) + '[ \t]+)"[^"\r\n]*"([ \t]*(?://[^\r\n]*)?)$'
    $matches = [regex]::Matches($text, $pattern)
    if ($matches.Count -ne 1) { throw 'Required configuration line missing or ambiguous.' }
    $m = $matches[0]
    $replacement = $m.Groups[1].Value + '"<LOCAL_VALUE>"' + $m.Groups[2].Value
    $text = $text.Substring(0, $m.Index) + $replacement + $text.Substring($m.Index + $m.Length)
  }
  $lines = $text.Split([char]10)
  if ($lines.Count -gt 10000) { throw 'Sketch has too many lines to compare.' }
  $sha = [System.Security.Cryptography.SHA256]::Create()
  try {
    $actual = New-Object 'System.Collections.Generic.List[string]'
    foreach ($line in $lines) {
      $fingerprint = ([BitConverter]::ToString($sha.ComputeHash($Utf8.GetBytes($line)))).Replace('-', '').ToLowerInvariant()
      $actual.Add($fingerprint)
    }
  } finally { $sha.Dispose() }
  $expected = $manifest.hashes
  $e = 0; $a = 0; $groups = 0
  Write-Output ("Reviewed lines: {0}; local lines: {1}." -f $expected.Count, $actual.Count)
  while ($e -lt $expected.Count -or $a -lt $actual.Count) {
    if ($e -lt $expected.Count -and $a -lt $actual.Count -and $expected[$e] -ceq $actual[$a]) { $e++; $a++; continue }
    $nextE = $expected.Count; $nextA = $actual.Count; $found = $false
    # Find two matching consecutive lines within a small window to realign
    # additions and deletions without ever displaying source or fingerprints.
    for ($distance = 1; $distance -le 64 -and -not $found; $distance++) {
      for ($de = 0; $de -le 32 -and $de -le $distance; $de++) {
        $da = $distance - $de
        if ($da -gt 32) { continue }
        $ie = $e + $de; $ia = $a + $da
        if ($ie -ge $expected.Count -or $ia -ge $actual.Count) { continue }
        if ($expected[$ie] -cne $actual[$ia]) { continue }
        if (($ie + 1 -lt $expected.Count) -and ($ia + 1 -lt $actual.Count) -and
            ($expected[$ie + 1] -cne $actual[$ia + 1])) { continue }
        $nextE = $ie; $nextA = $ia; $found = $true; break
      }
    }
    $groups++
    Write-Output ("Difference {0}: reviewed line {1} ({2} lines); local line {3} ({4} lines)." -f `
      $groups, ($e + 1), ($nextE - $e), ($a + 1), ($nextA - $a))
    $e = $nextE; $a = $nextA
    if ($groups -ge 30 -and ($e -lt $expected.Count -or $a -lt $actual.Count)) {
      Write-Output 'More differences exist; report limited to the first 30 groups.'
      break
    }
  }
  if ($groups -eq 0) { Write-Output 'Source matches the reviewed sketch after local settings are normalized.' }
  else { Write-Output 'Source differs. Do not upload. Send these line numbers for review.' }
} catch {
  # Error text is intentionally generic; do not leak source or settings.
  if ($_.Exception.Message -eq 'Fingerprint manifest mismatch.') { Write-Output 'Comparison stopped: fingerprint manifest mismatch.' }
  else { Write-Output 'Comparison stopped: check that the sketch and both diagnostic files are present.' }
  exit 1
}
