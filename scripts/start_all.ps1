param(
    [switch]$SkipInstall
)

$ErrorActionPreference = "Stop"
$Root = Resolve-Path (Join-Path $PSScriptRoot "..")
$MainFrontend = Join-Path $Root "frontend"
$AdminRoot = Join-Path $Root "ai-powered-voice-agents"
$AdminBackend = Join-Path $AdminRoot "backend"
$AdminFrontend = Join-Path $AdminRoot "frontend"
$Python = Join-Path $Root ".venv\Scripts\python.exe"

function Import-DotEnv {
    param([string]$Path)
    if (!(Test-Path $Path)) {
        return
    }
    foreach ($rawLine in Get-Content $Path) {
        $line = $rawLine.Trim()
        if ($line -and !$line.StartsWith("#") -and $line.Contains("=")) {
            $name, $value = $line -split "=", 2
            [Environment]::SetEnvironmentVariable($name.Trim(), $value.Trim(), "Process")
        }
    }
}

function Start-ServiceWindow {
    param(
        [string]$Title,
        [string]$WorkDir,
        [string]$Command
    )
    $cmdLine = "title $Title && cd /d `"$WorkDir`" && $Command"
    Start-Process cmd.exe -ArgumentList @("/k", $cmdLine)
}

if (!(Test-Path $Python)) {
    throw "Python virtual environment not found at $Python. Create it first or update scripts/start_all.ps1."
}

Import-DotEnv (Join-Path $Root ".env")

if (!$SkipInstall) {
    Write-Host "Installing Python dependencies for main app and admin panel..."
    & $Python -m pip install -r (Join-Path $Root "requirements.txt")
    & $Python -m pip install -r (Join-Path $AdminBackend "requirements.txt")

    if (!(Test-Path (Join-Path $MainFrontend "node_modules"))) {
        Write-Host "Installing main frontend dependencies..."
        Push-Location $MainFrontend
        npm.cmd install
        Pop-Location
    }

    if (!(Test-Path (Join-Path $AdminFrontend "node_modules"))) {
        Write-Host "Installing admin frontend dependencies..."
        Push-Location $AdminFrontend
        npm.cmd install
        Pop-Location
    }
}

Write-Host "Starting services..."
Start-ServiceWindow -Title "Customer Care Backend :8765" -WorkDir $Root -Command "`"$Python`" server.py"
Start-ServiceWindow -Title "Customer Care Frontend :5173" -WorkDir $MainFrontend -Command "npm.cmd run dev -- --host 0.0.0.0 --port 5173 --strictPort"
Start-ServiceWindow -Title "Admin Backend :8766" -WorkDir $AdminBackend -Command "`"$Python`" -m uvicorn main:app --host 0.0.0.0 --port 8766 --reload"

Write-Host ""
Write-Host "Admin panel:     http://localhost:8766/admin"
Write-Host "Admin backend:   http://localhost:8766"
Write-Host "Support UI:      http://localhost:8765/support"
Write-Host "Main app:        http://localhost:5173"
Write-Host "Main backend:    http://localhost:8765"
Write-Host ""
Write-Host "Opening admin panel first..."
Start-Sleep -Seconds 4
Start-Process "http://localhost:8766/admin"
Write-Host ""
Write-Host "Use Ctrl+C inside each opened service window to stop it."
