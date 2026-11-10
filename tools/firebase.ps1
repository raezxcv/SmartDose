param(
    [Parameter(ValueFromRemainingArguments = $true)]
    [string[]]$FirebaseArguments
)

$ErrorActionPreference = 'Stop'
$taskRoot = Split-Path -Parent $PSScriptRoot
$cli = Join-Path $taskRoot '.tools/firebase-cli/node_modules/firebase-tools/lib/bin/firebase.js'
$nodeCommand = Get-Command node -ErrorAction SilentlyContinue
$node = if ($nodeCommand) { $nodeCommand.Source } else {
    Join-Path $env:LOCALAPPDATA 'Programs/Python/Python313/Lib/site-packages/playwright/driver/node.exe'
}
if (-not (Test-Path -LiteralPath $node) -or -not (Test-Path -LiteralPath $cli)) {
    throw 'Node.js and the project-local firebase-tools package are required.'
}

# Keep login state inside this ignored workspace directory and avoid inheriting
# DEBUG, which makes the CLI echo verbose command and environment diagnostics.
$environmentNames = @('PATH', 'DEBUG', 'XDG_CONFIG_HOME', 'NO_UPDATE_NOTIFIER')
$previousEnvironment = @{}
foreach ($name in $environmentNames) {
    $previousEnvironment[$name] = [Environment]::GetEnvironmentVariable($name, 'Process')
}
try {
    $env:PATH = (Split-Path -Parent $node) + ';' + $env:PATH
    $env:DEBUG = ''
    $env:XDG_CONFIG_HOME = Join-Path $taskRoot '.tools/firebase-config'
    $env:NO_UPDATE_NOTIFIER = '1'
    Push-Location $taskRoot
    try {
        & $node $cli --project smart-pill-dispenser-baa02 @FirebaseArguments
        $cliExitCode = $LASTEXITCODE
    } finally { Pop-Location }
} finally {
    foreach ($name in $environmentNames) {
        [Environment]::SetEnvironmentVariable($name, $previousEnvironment[$name], 'Process')
    }
}
exit $cliExitCode
