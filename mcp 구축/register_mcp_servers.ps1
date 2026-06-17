$ErrorActionPreference = "Stop"

$codex = "C:\Users\jeeyo\AppData\Local\OpenAI\Codex\bin\07133f975a59dbd9\codex.exe"
$uv = "C:\Users\jeeyo\.local\bin\uv.exe"
$kisRoot = "C:\Users\jeeyo\open-trading-api\MCP\Kis Trading MCP"
$kisPython = Join-Path $kisRoot ".venv\Scripts\python.exe"
$kisLauncher = Join-Path $PSScriptRoot "kis_trade_demo_launcher.py"
$researchPython = "C:\Users\jeeyo\AppData\Local\Microsoft\WindowsApps\PythonSoftwareFoundation.Python.3.13_qbz5n2kfra8p0\python.exe"

$tradingRoot = Get-ChildItem "$env:USERPROFILE\OneDrive" -Directory |
    ForEach-Object { Join-Path $_.FullName "trading_system" } |
    Where-Object { Test-Path (Join-Path $_ "research") } |
    Select-Object -First 1

if (-not $tradingRoot) {
    throw "StockPulse trading_system 경로를 찾을 수 없습니다."
}

$researchSource = Join-Path $tradingRoot "mcp\research_mcp_server\src"
$researchRoot = Join-Path $tradingRoot "research"

function Test-McpRegistered {
    param([Parameter(Mandatory = $true)][string]$Name)

    $previousPreference = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    & $codex mcp get $Name *> $null
    $exitCode = $LASTEXITCODE
    $ErrorActionPreference = $previousPreference
    return $exitCode -eq 0
}

function Invoke-CodexMcp {
    param([Parameter(ValueFromRemainingArguments = $true)][string[]]$Arguments)

    $previousPreference = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    $output = & $codex mcp @Arguments 2>&1
    $exitCode = $LASTEXITCODE
    $ErrorActionPreference = $previousPreference
    $output | ForEach-Object { Write-Host $_ }
    if ($exitCode -ne 0) {
        throw "Codex MCP 설정 명령이 실패했습니다: $($Arguments -join ' ')"
    }
}

if (Test-McpRegistered "kis_trade_mcp") {
    Write-Host "kis_trade_mcp는 이미 등록되어 있어 유지합니다."
}
else {
    Invoke-CodexMcp add kis_trade_mcp `
        --env ENV=live `
        --env MCP_TYPE=stdio `
        -- $uv --directory $kisRoot run server.py
}

if (Test-McpRegistered "kis_trade_paper_mcp") {
    Write-Host "kis_trade_paper_mcp는 이미 등록되어 있어 유지합니다."
}
else {
    Invoke-CodexMcp add kis_trade_paper_mcp `
        --env ENV=live `
        --env MCP_TYPE=stdio `
        -- $kisPython $kisLauncher
}

if (Test-McpRegistered "research_mcp_server") {
    Write-Host "research_mcp_server는 이미 등록되어 있어 유지합니다."
}
else {
    Invoke-CodexMcp add research_mcp_server `
        --env "PYTHONPATH=$researchSource" `
        --env "STOCKPULSE_RESEARCH_ROOT=$researchRoot" `
        -- $researchPython -m research_mcp_server --transport stdio
}

Invoke-CodexMcp list
