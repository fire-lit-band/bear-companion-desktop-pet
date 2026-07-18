param(
    [switch]$BuildQaPackages
)

$ErrorActionPreference = "Stop"
$InstallerSource = Split-Path -Parent $MyInvocation.MyCommand.Path
$ProjectRoot = Split-Path -Parent $InstallerSource
$WorkspaceRoot = Split-Path -Parent $ProjectRoot
$AppName = -join [char[]](0x5C0F, 0x718A, 0x72EC, 0x7ACB, 0x684C, 0x5BA0)
$StandaloneLabel = -join [char[]](0x72EC, 0x7ACB, 0x7248)
$FolderLabel = -join [char[]](0x6587, 0x4EF6, 0x5939, 0x7248)
$InstallLabel = -join [char[]](0x5B89, 0x88C5, 0x7248)
$UninstallLabel = -join [char[]](0x5378, 0x8F7D)
$SetupLabel = -join [char[]](0x5B89, 0x88C5, 0x5305)
$FinalRoot = Join-Path $WorkspaceRoot ("outputs\" + $AppName + "_" + $StandaloneLabel)
$FolderVersion = Join-Path $FinalRoot $FolderLabel
$InstallerOutput = Join-Path $FinalRoot $InstallLabel
$WorkRoot = Join-Path $InstallerSource "work"
$PayloadRoot = Join-Path $WorkRoot "payload-root"
$InstallerStage = Join-Path $WorkRoot "installer-stage"
$UninstallerStage = Join-Path $WorkRoot "uninstaller-stage"
$IExpress = Join-Path $env:WINDIR "System32\iexpress.exe"

function Assert-WithinProject {
    param([string]$Path)
    $fullPath = [System.IO.Path]::GetFullPath($Path)
    $projectFullPath = [System.IO.Path]::GetFullPath($ProjectRoot) + "\"
    if (-not $fullPath.StartsWith($projectFullPath, [System.StringComparison]::OrdinalIgnoreCase)) {
        throw "Refusing to clean a path outside the project: $fullPath"
    }
}

function Write-Sed {
    param(
        [string]$Path,
        [string]$TargetName,
        [string]$FriendlyName,
        [string]$AppLaunched,
        [string]$QuietCommand,
        [string]$SourceFolder,
        [string[]]$Files
    )
    $stringRows = New-Object System.Collections.Generic.List[string]
    $sourceRows = New-Object System.Collections.Generic.List[string]
    for ($index = 0; $index -lt $Files.Count; $index++) {
        $stringRows.Add(('FILE{0}="{1}"' -f $index, $Files[$index]))
        $sourceRows.Add(('%FILE{0}%=' -f $index))
    }
    $sed = @(
        '[Version]'
        'Class=IEXPRESS'
        'SEDVersion=3'
        '[Options]'
        'PackagePurpose=InstallApp'
        'ShowInstallProgramWindow=0'
        'HideExtractAnimation=1'
        'UseLongFileName=1'
        'InsideCompressed=0'
        'CAB_FixedSize=0'
        'CAB_ResvCodeSigning=0'
        'RebootMode=N'
        'InstallPrompt=%InstallPrompt%'
        'DisplayLicense=%DisplayLicense%'
        'FinishMessage=%FinishMessage%'
        'TargetName=%TargetName%'
        'FriendlyName=%FriendlyName%'
        'AppLaunched=%AppLaunched%'
        'PostInstallCmd=%PostInstallCmd%'
        'AdminQuietInstCmd=%AdminQuietInstCmd%'
        'UserQuietInstCmd=%UserQuietInstCmd%'
        'SourceFiles=SourceFiles'
        '[Strings]'
        'InstallPrompt='
        'DisplayLicense='
        'FinishMessage='
        ("TargetName=" + $TargetName)
        ("FriendlyName=" + $FriendlyName)
        ("AppLaunched=" + $AppLaunched)
        'PostInstallCmd=<None>'
        ("AdminQuietInstCmd=" + $QuietCommand)
        ("UserQuietInstCmd=" + $QuietCommand)
    ) + $stringRows + @(
        '[SourceFiles]'
        ("SourceFiles0=" + $SourceFolder.TrimEnd('\') + "\")
        '[SourceFiles0]'
    ) + $sourceRows
    Set-Content -LiteralPath $Path -Value $sed -Encoding Unicode
}

function Invoke-IExpress {
    param(
        [string]$SedPath,
        [string]$ExpectedOutput
    )
    $process = Start-Process `
        -FilePath $IExpress `
        -ArgumentList @('/N', '/Q', $SedPath) `
        -WorkingDirectory (Split-Path -Parent $SedPath) `
        -Wait `
        -PassThru `
        -WindowStyle Hidden
    if ($process.ExitCode -ne 0 -or -not (Test-Path -LiteralPath $ExpectedOutput -PathType Leaf)) {
        throw "IExpress failed for $SedPath with exit code $($process.ExitCode)."
    }
}

if (-not (Test-Path -LiteralPath $IExpress -PathType Leaf)) {
    throw "IExpress is not available: $IExpress"
}
if (-not (Test-Path -LiteralPath $FolderVersion -PathType Container)) {
    throw "Folder build is missing: $FolderVersion"
}

if (Test-Path -LiteralPath $WorkRoot) {
    Assert-WithinProject -Path $WorkRoot
    Remove-Item -LiteralPath $WorkRoot -Recurse -Force
}
New-Item -ItemType Directory -Path $PayloadRoot, $InstallerStage, $UninstallerStage, $InstallerOutput -Force | Out-Null

$uninstallScriptSource = Join-Path $InstallerSource "uninstall.ps1"
$uninstallScriptStage = Join-Path $UninstallerStage "uninstall.ps1"
Copy-Item -LiteralPath $uninstallScriptSource -Destination $uninstallScriptStage
$uninstallLauncher = Join-Path $UninstallerStage "launch_uninstall.cmd"
@(
    '@echo off'
    'set "PS=%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe"'
    'if exist "%SystemRoot%\Sysnative\WindowsPowerShell\v1.0\powershell.exe" set "PS=%SystemRoot%\Sysnative\WindowsPowerShell\v1.0\powershell.exe"'
    'if /I "%~1"=="QUIET" ('
    '  "%PS%" -NoLogo -NoProfile -ExecutionPolicy Bypass -File "%~dp0uninstall.ps1" -Silent -KeepData'
    '  exit /b %errorlevel%'
    ')'
    '"%PS%" -NoLogo -NoProfile -ExecutionPolicy Bypass -File "%~dp0uninstall.ps1"'
    'exit /b %errorlevel%'
) | Set-Content -LiteralPath $uninstallLauncher -Encoding ASCII
$uninstallerTemp = Join-Path $WorkRoot "BearPetUninstaller.exe"
$uninstallerSed = Join-Path $WorkRoot "uninstaller.sed"
Write-Sed `
    -Path $uninstallerSed `
    -TargetName $uninstallerTemp `
    -FriendlyName "Bear Desktop Pet Uninstaller" `
    -AppLaunched "cmd.exe /d /c launch_uninstall.cmd NORMAL" `
    -QuietCommand "cmd.exe /d /c launch_uninstall.cmd QUIET" `
    -SourceFolder $UninstallerStage `
    -Files @("launch_uninstall.cmd", "uninstall.ps1")
Invoke-IExpress -SedPath $uninstallerSed -ExpectedOutput $uninstallerTemp

Copy-Item -Path (Join-Path $FolderVersion "*") -Destination $PayloadRoot -Recurse -Force
Copy-Item -LiteralPath (Join-Path $FinalRoot ((-join [char[]](0x4F7F, 0x7528, 0x8BF4, 0x660E)) + ".md")) -Destination $PayloadRoot -Force
Set-Content -LiteralPath (Join-Path $PayloadRoot ".bearpet-install.json") -Value '{"app_id":"BearCompanionDesktopPet","version":"1.0.0"}' -Encoding ASCII

$payloadAssets = Join-Path $PayloadRoot "_internal\assets"
$payloadAssetCount = @(Get-ChildItem -LiteralPath $payloadAssets -Filter "*.gif" -File).Count
if ($payloadAssetCount -ne 28) {
    throw "Payload asset count is $payloadAssetCount, expected 28."
}

$payloadZip = Join-Path $InstallerStage "payload.zip"
Compress-Archive -Path (Join-Path $PayloadRoot "*") -DestinationPath $payloadZip -CompressionLevel Optimal
Copy-Item -LiteralPath (Join-Path $InstallerSource "install.ps1") -Destination (Join-Path $InstallerStage "install.ps1")
$payloadHash = (Get-FileHash -LiteralPath $payloadZip -Algorithm SHA256).Hash.ToUpperInvariant()
Set-Content -LiteralPath (Join-Path $InstallerStage "payload.sha256") -Value $payloadHash -Encoding ASCII
Copy-Item -LiteralPath $uninstallerTemp -Destination (Join-Path $InstallerStage "uninstall.exe")
$installLauncher = Join-Path $InstallerStage "launch_install.cmd"
@(
    '@echo off'
    'set "PS=%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe"'
    'if exist "%SystemRoot%\Sysnative\WindowsPowerShell\v1.0\powershell.exe" set "PS=%SystemRoot%\Sysnative\WindowsPowerShell\v1.0\powershell.exe"'
    'if /I "%~1"=="QUIET" ('
    '  "%PS%" -NoLogo -NoProfile -ExecutionPolicy Bypass -File "%~dp0install.ps1" -Silent -NoLaunch'
    '  exit /b %errorlevel%'
    ')'
    '"%PS%" -NoLogo -NoProfile -ExecutionPolicy Bypass -File "%~dp0install.ps1"'
    'exit /b %errorlevel%'
) | Set-Content -LiteralPath $installLauncher -Encoding ASCII

$setupTemp = Join-Path $WorkRoot "BearPetSetup.exe"
$setupSed = Join-Path $WorkRoot "setup.sed"
Write-Sed `
    -Path $setupSed `
    -TargetName $setupTemp `
    -FriendlyName "Bear Desktop Pet Setup" `
    -AppLaunched "cmd.exe /d /c launch_install.cmd NORMAL" `
    -QuietCommand "cmd.exe /d /c launch_install.cmd QUIET" `
    -SourceFolder $InstallerStage `
    -Files @("launch_install.cmd", "install.ps1", "payload.zip", "payload.sha256", "uninstall.exe")
Invoke-IExpress -SedPath $setupSed -ExpectedOutput $setupTemp

$finalSetup = Join-Path $InstallerOutput ($AppName + "_" + $SetupLabel + ".exe")
if (Test-Path -LiteralPath $finalSetup) {
    Remove-Item -LiteralPath $finalSetup -Force
}
Move-Item -LiteralPath $setupTemp -Destination $finalSetup

if ($BuildQaPackages) {
    $qaInstallRoot = Join-Path $env:TEMP "BearPetInstallerQA-Codex"
    $qaSetup = Join-Path $WorkRoot "BearPetSetup-QA.exe"
    $qaSetupSed = Join-Path $WorkRoot "setup-qa.sed"
    $qaLauncher = Join-Path $InstallerStage "launch_install_qa.cmd"
    @(
        '@echo off'
        'set "PS=%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe"'
        'if exist "%SystemRoot%\Sysnative\WindowsPowerShell\v1.0\powershell.exe" set "PS=%SystemRoot%\Sysnative\WindowsPowerShell\v1.0\powershell.exe"'
        ('"%PS%" -NoLogo -NoProfile -ExecutionPolicy Bypass -File "%~dp0install.ps1" -InstallRoot "{0}" -Silent -NoLaunch -NoShortcuts -TestMode' -f $qaInstallRoot)
        'exit /b %errorlevel%'
    ) | Set-Content -LiteralPath $qaLauncher -Encoding ASCII
    Write-Sed `
        -Path $qaSetupSed `
        -TargetName $qaSetup `
        -FriendlyName "Bear Desktop Pet Setup QA" `
        -AppLaunched "cmd.exe /d /c launch_install_qa.cmd" `
        -QuietCommand "cmd.exe /d /c launch_install_qa.cmd" `
        -SourceFolder $InstallerStage `
        -Files @("launch_install_qa.cmd", "install.ps1", "payload.zip", "payload.sha256", "uninstall.exe")
    Invoke-IExpress -SedPath $qaSetupSed -ExpectedOutput $qaSetup

    $qaUninstaller = Join-Path $WorkRoot "BearPetUninstaller-QA.exe"
    $qaUninstallSed = Join-Path $WorkRoot "uninstaller-qa.sed"
    $qaUninstallLauncher = Join-Path $UninstallerStage "launch_uninstall_qa.cmd"
    @(
        '@echo off'
        'set "PS=%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe"'
        'if exist "%SystemRoot%\Sysnative\WindowsPowerShell\v1.0\powershell.exe" set "PS=%SystemRoot%\Sysnative\WindowsPowerShell\v1.0\powershell.exe"'
        ('"%PS%" -NoLogo -NoProfile -ExecutionPolicy Bypass -File "%~dp0uninstall.ps1" -InstallRoot "{0}" -Silent -KeepData -NoShortcuts -TestMode' -f $qaInstallRoot)
        'exit /b %errorlevel%'
    ) | Set-Content -LiteralPath $qaUninstallLauncher -Encoding ASCII
    Write-Sed `
        -Path $qaUninstallSed `
        -TargetName $qaUninstaller `
        -FriendlyName "Bear Desktop Pet Uninstaller QA" `
        -AppLaunched "cmd.exe /d /c launch_uninstall_qa.cmd" `
        -QuietCommand "cmd.exe /d /c launch_uninstall_qa.cmd" `
        -SourceFolder $UninstallerStage `
        -Files @("launch_uninstall_qa.cmd", "uninstall.ps1")
    Invoke-IExpress -SedPath $qaUninstallSed -ExpectedOutput $qaUninstaller
}

Write-Output $finalSetup
