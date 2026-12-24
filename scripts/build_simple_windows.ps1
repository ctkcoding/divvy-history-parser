# Build the Windows simple app artifact (DivvyHistory.exe + zip).
#
# Run from the repo root:
#   scripts/build_simple_windows.ps1 [-SkipTests] [-Version 1.2.3]
#
# Steps: install deps -> pytest (unless -SkipTests) -> stamp version ->
# PyInstaller onedir .exe (windowed; native app window) -> artifact smoke test ->
# dist-zips\DivvyHistory-<version>-Windows.zip (app + README + extension).

param(
  [switch]$SkipTests,
  [string]$Version
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root

$Python = if ($env:PYTHON) { $env:PYTHON } else { "python" }
if (-not $Version) {
  $sha = & git rev-parse --short HEAD 2>$null
  if (-not $sha) { $sha = "unknown" }
  $Version = "0.0.0-dev+$sha"
}

& $Python -m pip install -r requirements.txt -r build-requirements.txt -r simple-requirements.txt

if (-not $SkipTests) {
  & $Python -m pytest tests
}

# Stamp the version into app/version.py; restore afterwards.
$VersionFile = Join-Path $Root "app/version.py"
Copy-Item $VersionFile "$VersionFile.bak"
try {
  $stamp = @"
import pathlib
import re
import sys

path = pathlib.Path("app/version.py")
path.write_text(
    re.sub(
        r'__version__ = ".*?"',
        f'__version__ = "{sys.argv[1]}"',
        path.read_text(),
        count=1,
    )
)
"@
  $stamp | & $Python - $Version
  if ($LASTEXITCODE -ne 0) { throw "version stamp failed" }

  & $Python -m PyInstaller --clean --noconfirm scripts/simple.spec
  if ($LASTEXITCODE -ne 0) { throw "PyInstaller build failed" }
} finally {
  Move-Item -Force "$VersionFile.bak" $VersionFile
}

$Exe = Join-Path $Root "dist/DivvyHistory/DivvyHistory.exe"
if (-not (Test-Path $Exe)) { throw "expected binary at $Exe" }

& $Python scripts/smoke_simple.py --exe $Exe --version $Version --no-browser
if ($LASTEXITCODE -ne 0) { throw "smoke test failed" }

$Stage = Join-Path $Root "build/tmp/package-windows"
if (Test-Path $Stage) { Remove-Item -Recurse -Force $Stage }
$Inner = Join-Path $Stage "DivvyHistory-Windows"
New-Item -ItemType Directory -Path $Inner | Out-Null
Copy-Item -Recurse (Join-Path $Root "dist/DivvyHistory") (Join-Path $Inner "DivvyHistory")
Copy-Item (Join-Path $Root "README-START-HERE.md") $Inner
Copy-Item -Recurse (Join-Path $Root "web-extension") (Join-Path $Inner "browser-extension")
New-Item -ItemType Directory -Path (Join-Path $Root "dist-zips") | Out-Null
$Zip = Join-Path $Root "dist-zips/DivvyHistory-$Version-Windows.zip"
if (Test-Path $Zip) { Remove-Item -Force $Zip }
Compress-Archive -Path $Inner -DestinationPath $Zip

Write-Host "Built dist-zips/DivvyHistory-$Version-Windows.zip"
