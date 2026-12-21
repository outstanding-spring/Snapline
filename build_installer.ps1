param([string]$Version = "1.0.3")
$ErrorActionPreference = "Stop"

$appDir = $PSScriptRoot
$workspace = (Resolve-Path (Join-Path $appDir "..\..")).Path
$source = Join-Path $appDir "snapline.py"
$distRoot = Join-Path $workspace "work\dist"
$buildRoot = Join-Path $workspace "work\pyinstaller"
$specRoot = Join-Path $workspace "work"
$releaseDir = Join-Path $appDir "release"
$iss = Join-Path $appDir "installer.iss"

python -m pip install -r (Join-Path $appDir "requirements.txt")
if ($LASTEXITCODE -ne 0) { throw "Runtime dependency installation failed." }
$buildRequirements = Join-Path $appDir "build-requirements.txt"
python -m pip install -r $buildRequirements
if ($LASTEXITCODE -ne 0) { throw "Build tool installation failed." }

$versionParts = @($Version.Split('.'))
if ($versionParts.Count -lt 2 -or $versionParts.Count -gt 4 -or
    @($versionParts | Where-Object { $_ -notmatch '^\d+$' }).Count -gt 0) {
    throw "Version must contain two to four numeric parts, for example 1.0.1."
}
while ($versionParts.Count -lt 4) { $versionParts += "0" }
$versionTuple = "(" + ($versionParts -join ", ") + ")"
$versionInfo = Join-Path $workspace "work\version_info_$Version.txt"
New-Item -ItemType Directory -Force -Path (Split-Path -Parent $versionInfo) | Out-Null
$versionTemplate = Get-Content -LiteralPath (Join-Path $appDir "version_info.txt") -Raw
$versionTemplate = $versionTemplate.Replace("filevers=(1, 0, 0, 0)", "filevers=$versionTuple")
$versionTemplate = $versionTemplate.Replace("prodvers=(1, 0, 0, 0)", "prodvers=$versionTuple")
$versionTemplate = $versionTemplate.Replace("'FileVersion', '1.0.0'", "'FileVersion', '$Version'")
$versionTemplate = $versionTemplate.Replace("'ProductVersion', '1.0.0'", "'ProductVersion', '$Version'")
[System.IO.File]::WriteAllText($versionInfo, $versionTemplate, [System.Text.UTF8Encoding]::new($false))
$appVersionFile = Join-Path $workspace "work\app_version.txt"
[System.IO.File]::WriteAllText($appVersionFile, $Version, [System.Text.UTF8Encoding]::new($false))

python -m PyInstaller --clean --noconfirm --windowed --onedir `
    --name Snapline --icon (Join-Path $appDir "Snapline.ico") `
    --version-file $versionInfo `
    --add-data "$appVersionFile;." `
    --hidden-import pystray._win32 `
    --distpath $distRoot --workpath $buildRoot --specpath $specRoot $source
if ($LASTEXITCODE -ne 0) { throw "PyInstaller build failed." }

$isccCandidates = @(
    (Join-Path ${env:LOCALAPPDATA} "Programs\Inno Setup 7\ISCC.exe"),
    (Join-Path ${env:LOCALAPPDATA} "Programs\Inno Setup 6\ISCC.exe"),
    (Join-Path ${env:ProgramFiles(x86)} "Inno Setup 7\ISCC.exe"),
    (Join-Path $env:ProgramFiles "Inno Setup 7\ISCC.exe"),
    (Join-Path ${env:ProgramFiles(x86)} "Inno Setup 6\ISCC.exe"),
    (Join-Path $env:ProgramFiles "Inno Setup 6\ISCC.exe")
)
$iscc = $isccCandidates | Where-Object { Test-Path -LiteralPath $_ } | Select-Object -First 1
if (-not $iscc) { throw "Inno Setup Compiler (ISCC.exe) was not found. Install JRSoftware.InnoSetup.7, then rerun this script." }

New-Item -ItemType Directory -Force -Path $releaseDir | Out-Null
& $iscc "/DAppVersion=$Version" "/DSourceDir=$distRoot\Snapline" "/DOutputDir=$releaseDir" $iss
if ($LASTEXITCODE -ne 0) { throw "Inno Setup compilation failed." }
Write-Host "Installer created: $(Join-Path $releaseDir "Snapline-Setup-$Version.exe")"
