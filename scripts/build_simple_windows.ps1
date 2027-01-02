# Build the Windows simple app artifact (BikeshareHistory.exe + zip).
#
# Run from the repo root:
#   scripts/build_simple_windows.ps1 [-SkipTests] [-Version 1.2.3]
#
# Steps: install deps -> fetch pinned og binary -> pytest (unless -SkipTests)
# -> stamp version -> PyInstaller onedir .exe (windowed; native app window)
# -> artifact smoke test -> dist-zips\BikeshareHistory-<version>-Windows.zip
# (app + README + extension).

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

# Pinned open-geocode binary for offline location packs (bundled by simple.spec).
& $Python scripts/fetch_og.py
if ($LASTEXITCODE -ne 0) { throw "open-geocode binary fetch failed" }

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

$Exe = Join-Path $Root "dist/BikeshareHistory/BikeshareHistory.exe"
if (-not (Test-Path $Exe)) { throw "expected binary at $Exe" }

# The committed zoom 11-13 tile archive should ride along in the bundle;
# BIKESHARE_WITH_MAP=0 (or a missing artifact) ships without the offline map.
$SmokeArgs = @("--exe", $Exe, "--version", $Version, "--no-browser")
$WithMap = if ($env:BIKESHARE_WITH_MAP) { $env:BIKESHARE_WITH_MAP } elseif ($env:DIVVY_WITH_MAP) { $env:DIVVY_WITH_MAP } else { "1" }
if ($WithMap -eq "0") {
  Write-Host "BIKESHARE_WITH_MAP=0: building without bundled map tiles."
  $SmokeArgs += "--no-tiles"
}
elseif (-not (Test-Path (Join-Path $Root "app/data/simple/chicago_simple.pmtiles"))) {
  Write-Warning "app/data/simple/chicago_simple.pmtiles is missing; rebuild it with scripts/build_simple_pmtiles.sh. This zip ships without the offline map."
  $SmokeArgs += "--no-tiles"
}

& $Python scripts/smoke_simple.py $SmokeArgs
if ($LASTEXITCODE -ne 0) { throw "smoke test failed" }

$Stage = Join-Path $Root "build/tmp/package-windows"
if (Test-Path $Stage) { Remove-Item -Recurse -Force $Stage }
$Inner = Join-Path $Stage "BikeshareHistory-Windows"
New-Item -ItemType Directory -Path $Inner | Out-Null
Copy-Item -Recurse (Join-Path $Root "dist/BikeshareHistory") (Join-Path $Inner "BikeshareHistory")
Copy-Item (Join-Path $Root "README-START-HERE.md") $Inner
Copy-Item -Recurse (Join-Path $Root "web-extension") (Join-Path $Inner "browser-extension")
New-Item -ItemType Directory -Path (Join-Path $Root "dist-zips") | Out-Null
$Zip = Join-Path $Root "dist-zips/BikeshareHistory-$Version-Windows.zip"
if (Test-Path $Zip) { Remove-Item -Force $Zip }
Compress-Archive -Path $Inner -DestinationPath $Zip

Write-Host "Built dist-zips/BikeshareHistory-$Version-Windows.zip"
