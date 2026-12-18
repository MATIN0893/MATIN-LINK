$ErrorActionPreference = 'Stop'

$codeCommand = Get-Command 'Code.exe' -CommandType Application -ErrorAction SilentlyContinue |
    Select-Object -First 1
$codeExe = if ($codeCommand) { $codeCommand.Source } else { $null }
if (-not $codeExe) {
    $codeCandidates = @(
        (Join-Path $env:LOCALAPPDATA 'Programs\Microsoft VS Code\Code.exe'),
        (Join-Path $env:ProgramFiles 'Microsoft VS Code\Code.exe')
    )
    if (${env:ProgramFiles(x86)}) {
        $codeCandidates += Join-Path ${env:ProgramFiles(x86)} 'Microsoft VS Code\Code.exe'
    }
    $codeExe = $codeCandidates |
        Where-Object { Test-Path -LiteralPath $_ } |
        Select-Object -First 1
}
$userDataDir = Join-Path $env:APPDATA 'Code'
$extensionsDir = Join-Path $env:USERPROFILE '.vscode\extensions'
$workspace = $PSScriptRoot
$settingsPath = Join-Path $env:LOCALAPPDATA 'MATIN DESKTOP COMMANDER\settings.json'
$tokenExported = $false
$tokenBytes = $null
$protectedTokenBytes = $null
$settings = $null
$token = $null

try {
    if (Get-Process -Name Code -ErrorAction SilentlyContinue) {
        throw 'VS Code is still running. Save your work, close all VS Code windows, then run this script.'
    }

    if (-not $codeExe) {
        throw 'VS Code was not found on PATH or in its standard per-user/system installation folders.'
    }

    foreach ($path in @($codeExe, $userDataDir, $extensionsDir, $workspace, $settingsPath)) {
        if (-not (Test-Path -LiteralPath $path)) {
            throw "Required path is missing: $path"
        }
    }

    try {
        $settings = Get-Content -LiteralPath $settingsPath -Raw | ConvertFrom-Json -ErrorAction Stop
    }
    catch {
        throw 'MATIN settings.json could not be parsed; its contents were not displayed.'
    }

    if ($settings.api_token_protected -is [string] -and
        -not [string]::IsNullOrWhiteSpace($settings.api_token_protected)) {
        try {
            Add-Type -AssemblyName System.Security
            $protectedTokenBytes = [Convert]::FromBase64String($settings.api_token_protected)
            $tokenBytes = [System.Security.Cryptography.ProtectedData]::Unprotect(
                $protectedTokenBytes,
                $null,
                [System.Security.Cryptography.DataProtectionScope]::CurrentUser
            )
            $token = [System.Text.Encoding]::UTF8.GetString($tokenBytes)
        }
        catch {
            throw 'MATIN API token could not be decrypted for this Windows user.'
        }
    }
    elseif ($settings.api_token -is [string] -and
        -not [string]::IsNullOrWhiteSpace($settings.api_token)) {
        $token = $settings.api_token
    }
    else {
        throw 'MATIN settings.json does not contain a valid API token.'
    }

    $env:MATIN_MCP_TOKEN = $token
    $tokenExported = $true

    Start-Process -FilePath $codeExe -ArgumentList @(
        "--user-data-dir=`"$userDataDir`"",
        "--extensions-dir=`"$extensionsDir`"",
        "`"$workspace`""
    ) | Out-Null
}
finally {
    if ($tokenExported) {
        Remove-Item Env:\MATIN_MCP_TOKEN -ErrorAction SilentlyContinue
    }

    if ($tokenBytes) {
        [Array]::Clear($tokenBytes, 0, $tokenBytes.Length)
    }
    $tokenBytes = $null
    $protectedTokenBytes = $null
    $settings = $null
    $token = $null
}
