# Builds standalone Windows executables:
#   dist\YT to MP3.exe   (desktop app, no console window)
#   dist\yt2mp3-cli.exe  (command-line tool)
# Requires: setup.bat has been run once (or run this script; it installs what it needs).

$ErrorActionPreference = "Stop"
Set-Location -LiteralPath $PSScriptRoot

$python = Join-Path $PSScriptRoot ".venv\Scripts\python.exe"
if (-not (Test-Path -LiteralPath $python)) {
    & cmd /c "setup.bat --quiet"
    if ($LASTEXITCODE -ne 0) { throw "setup.bat failed" }
}

& $python -m pip install --disable-pip-version-check -r requirements-build.txt
if ($LASTEXITCODE -ne 0) { throw "Could not install build dependencies" }

if (-not (Test-Path -LiteralPath "assets\app.ico")) {
    & $python "tools\make_icon.py"
    if ($LASTEXITCODE -ne 0) { throw "Could not generate the app icon" }
}

$common = @(
    "--noconfirm", "--clean", "--onefile",
    "--icon", "assets\app.ico",
    "--add-data", "assets\app.ico;assets",
    "--add-data", "vendor\qjs.exe;vendor",
    "--collect-all", "yt_dlp_ejs",
    "--version-file", "version_info.txt"
)

Write-Host "`nBuilding desktop app..." -ForegroundColor Cyan
& $python -m PyInstaller @common --windowed --name "YT to MP3" "yt2mp3.py"
if ($LASTEXITCODE -ne 0) { throw "Desktop build failed" }

Write-Host "`nBuilding command-line tool..." -ForegroundColor Cyan
& $python -m PyInstaller @common --console --name "yt2mp3-cli" "yt2mp3_cli.py"
if ($LASTEXITCODE -ne 0) { throw "CLI build failed" }

Copy-Item -LiteralPath "dist\YT to MP3.exe" -Destination ".\YT to MP3.exe" -Force
Write-Host "`nBuild complete:" -ForegroundColor Green
Write-Host "  $PSScriptRoot\YT to MP3.exe   (double-click to run)"
Write-Host "  $PSScriptRoot\dist\yt2mp3-cli.exe   (run from a terminal)"
