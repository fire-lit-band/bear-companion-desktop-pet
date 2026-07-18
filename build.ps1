param(
    [string]$Python = "C:\Python314\python.exe"
)

$ErrorActionPreference = "Stop"
$Project = Split-Path -Parent $MyInvocation.MyCommand.Path
$Venv = Join-Path $Project ".venv-build"
$BuildPython = Join-Path $Venv "Scripts\python.exe"
$Dist = Join-Path $Project "dist"
$Build = Join-Path $Project "build"
$AppName = -join [char[]](0x5C0F, 0x718A, 0x72EC, 0x7ACB, 0x684C, 0x5BA0)
$SingleFileName = $AppName + "_" + (-join [char[]](0x5355, 0x6587, 0x4EF6, 0x7248))

if (-not (Test-Path -LiteralPath $BuildPython)) {
    & $Python -m venv $Venv
}

& $BuildPython -m pip install --disable-pip-version-check -r (Join-Path $Project "requirements-build.txt")
& $BuildPython -m unittest discover -s (Join-Path $Project "tests") -v
& $BuildPython (Join-Path $Project "validate_assets.py")

if (Test-Path -LiteralPath $Dist) {
    Remove-Item -LiteralPath $Dist -Recurse -Force
}
if (Test-Path -LiteralPath $Build) {
    Remove-Item -LiteralPath $Build -Recurse -Force
}

Push-Location $Project
try {
    & $BuildPython -m PyInstaller `
        --noconfirm `
        --clean `
        --windowed `
        --icon "pet_icon.ico" `
        --version-file "version_info.txt" `
        --onedir `
        --name $AppName `
        --add-data "assets;assets" `
        --add-data "assets.json;." `
        --add-data "settings.json;." `
        pet_app.py

    & $BuildPython -m PyInstaller `
        --noconfirm `
        --clean `
        --windowed `
        --icon "pet_icon.ico" `
        --version-file "version_info.txt" `
        --onefile `
        --name $SingleFileName `
        --add-data "assets;assets" `
        --add-data "assets.json;." `
        --add-data "settings.json;." `
        pet_app.py
}
finally {
    Pop-Location
}

Write-Output "Build completed: $Dist"
