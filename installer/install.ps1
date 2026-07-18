param(
    [string]$InstallRoot = "",
    [switch]$Silent,
    [switch]$NoLaunch,
    [switch]$NoShortcuts,
    [switch]$TestMode
)

$ErrorActionPreference = "Stop"
$AppName = "小熊独立桌宠"
$AppExeName = "$AppName.exe"
$UninstallerName = "卸载小熊独立桌宠.exe"
$DefaultInstallRoot = Join-Path $env:LOCALAPPDATA "Programs\$AppName"
$StateRoot = Join-Path $env:LOCALAPPDATA "BearCompanionDesktopPet"
$UninstallerRoot = Join-Path $StateRoot "Installer"
$UninstallerPath = Join-Path $UninstallerRoot $UninstallerName

function Show-Message {
    param(
        [string]$Text,
        [string]$Title = $AppName,
        [string]$Buttons = "OK",
        [string]$Icon = "Information"
    )
    Add-Type -AssemblyName System.Windows.Forms
    $buttonValue = [Enum]::Parse([System.Windows.Forms.MessageBoxButtons], $Buttons)
    $iconValue = [Enum]::Parse([System.Windows.Forms.MessageBoxIcon], $Icon)
    return [System.Windows.Forms.MessageBox]::Show($Text, $Title, $buttonValue, $iconValue)
}

function New-Shortcut {
    param(
        [string]$ShortcutPath,
        [string]$TargetPath,
        [string]$WorkingDirectory,
        [string]$Description
    )
    $shell = New-Object -ComObject WScript.Shell
    $shortcut = $shell.CreateShortcut($ShortcutPath)
    $shortcut.TargetPath = $TargetPath
    $shortcut.WorkingDirectory = $WorkingDirectory
    $shortcut.IconLocation = "$TargetPath,0"
    $shortcut.Description = $Description
    $shortcut.Save()
}

function Remove-ShortcutIfOwned {
    param(
        [string]$ShortcutPath,
        [string]$ExpectedTarget
    )
    if (-not (Test-Path -LiteralPath $ShortcutPath -PathType Leaf)) {
        return
    }
    try {
        $shell = New-Object -ComObject WScript.Shell
        $shortcut = $shell.CreateShortcut($ShortcutPath)
        if ([System.IO.Path]::GetFullPath($shortcut.TargetPath) -eq [System.IO.Path]::GetFullPath($ExpectedTarget)) {
            Remove-Item -LiteralPath $ShortcutPath -Force
        }
    }
    catch {
        return
    }
}

function Assert-ProductMarker {
    param([string]$Root)
    $markerPath = Join-Path $Root ".bearpet-install.json"
    if (-not (Test-Path -LiteralPath $markerPath -PathType Leaf)) {
        throw "目标目录缺少产品标记。"
    }
    try {
        $marker = Get-Content -LiteralPath $markerPath -Raw | ConvertFrom-Json
    }
    catch {
        throw "目标目录的产品标记无法读取。"
    }
    if ($marker.app_id -ne "BearCompanionDesktopPet") {
        throw "目标目录不属于本桌宠。"
    }
}

function Assert-NoReparsePoints {
    param([string]$Root)
    $items = @((Get-Item -LiteralPath $Root -Force)) + @(Get-ChildItem -LiteralPath $Root -Recurse -Force)
    foreach ($item in $items) {
        if (($item.Attributes -band [System.IO.FileAttributes]::ReparsePoint) -ne 0) {
            throw "目录中存在链接或重定向项目，为避免误操作已停止安装。"
        }
    }
}

function Stop-InstalledPet {
    param([string]$TargetExe)
    $expected = [System.IO.Path]::GetFullPath($TargetExe)
    foreach ($process in @(Get-Process -Name $AppName -ErrorAction SilentlyContinue)) {
        try {
            if ([System.IO.Path]::GetFullPath($process.Path) -eq $expected) {
                Stop-Process -Id $process.Id -Force -ErrorAction Stop
                if (-not $process.WaitForExit(5000)) {
                    throw "桌宠进程未能及时退出。"
                }
            }
        }
        catch {
            if (-not $process.HasExited) {
                throw "无法关闭正在运行的小熊桌宠，请先右键退出后再安装。"
            }
        }
    }
}

try {
    if (-not [Environment]::Is64BitOperatingSystem) {
        throw "这个安装包只支持 64 位 Windows 10/11。"
    }

    if ([string]::IsNullOrWhiteSpace($InstallRoot)) {
        $InstallRoot = $DefaultInstallRoot
    }
    $InstallRoot = [System.IO.Path]::GetFullPath($InstallRoot)
    $defaultFullPath = [System.IO.Path]::GetFullPath($DefaultInstallRoot)
    if (-not $TestMode -and $InstallRoot -ne $defaultFullPath) {
        throw "正式安装只允许写入当前用户的桌宠目录。"
    }
    if ($TestMode) {
        $testParent = [System.IO.Path]::GetFullPath((Split-Path -Parent $InstallRoot))
        $safeTestParent = [System.IO.Path]::GetFullPath($env:TEMP)
        if ($testParent -ne $safeTestParent -or [System.IO.Path]::GetFileName($InstallRoot) -notlike "BearPetInstallerQA*") {
            throw "测试安装目录不符合安全限制。"
        }
    }

    $payloadPath = Join-Path $PSScriptRoot "payload.zip"
    $payloadHashPath = Join-Path $PSScriptRoot "payload.sha256"
    $uninstallerSource = Join-Path $PSScriptRoot "uninstall.exe"
    if (-not (Test-Path -LiteralPath $payloadPath -PathType Leaf)) {
        throw "安装数据不完整：找不到 payload.zip。"
    }
    if (-not (Test-Path -LiteralPath $payloadHashPath -PathType Leaf)) {
        throw "安装数据不完整：找不到校验文件。"
    }
    if (-not (Test-Path -LiteralPath $uninstallerSource -PathType Leaf)) {
        throw "安装数据不完整：找不到卸载程序。"
    }
    $expectedPayloadHash = (Get-Content -LiteralPath $payloadHashPath -Raw).Trim().ToUpperInvariant()
    $actualPayloadHash = (Get-FileHash -LiteralPath $payloadPath -Algorithm SHA256).Hash.ToUpperInvariant()
    if ($expectedPayloadHash -ne $actualPayloadHash) {
        throw "安装数据校验失败，安装包可能已损坏。"
    }

    $createDesktopShortcut = -not $NoShortcuts
    if (-not $Silent) {
        $confirm = Show-Message `
            -Text "将把小熊桌宠安装到：`n`n$InstallRoot`n`n安装不需要管理员权限。是否继续？" `
            -Buttons "YesNo" `
            -Icon "Question"
        if ($confirm.ToString() -ne "Yes") {
            exit 0
        }

        $shortcutChoice = Show-Message `
            -Text "是否在桌面创建“小熊独立桌宠”快捷方式？`n`n开始菜单入口和卸载程序会自动创建。" `
            -Buttons "YesNoCancel" `
            -Icon "Question"
        if ($shortcutChoice.ToString() -eq "Cancel") {
            exit 0
        }
        $createDesktopShortcut = $shortcutChoice.ToString() -eq "Yes"
    }

    $installParent = Split-Path -Parent $InstallRoot
    New-Item -ItemType Directory -Path $installParent -Force | Out-Null
    $stagingRoot = Join-Path $installParent (".BearPet-install-" + [Guid]::NewGuid().ToString("N"))
    $backupRoot = Join-Path $installParent (".BearPet-backup-" + [Guid]::NewGuid().ToString("N"))
    $hadPreviousInstall = Test-Path -LiteralPath $InstallRoot
    $newInstallPlaced = $false
    $previousInstallMoved = $false
    $programFilesCommitted = $false
    $integrationWarning = ""

    try {
        Expand-Archive -LiteralPath $payloadPath -DestinationPath $stagingRoot -Force
        $stagedExe = Join-Path $stagingRoot $AppExeName
        $stagedAssets = Join-Path $stagingRoot "_internal\assets"
        $stagedMarker = Join-Path $stagingRoot ".bearpet-install.json"
        if (-not (Test-Path -LiteralPath $stagedExe -PathType Leaf)) {
            throw "安装数据缺少桌宠主程序。"
        }
        Assert-ProductMarker -Root $stagingRoot
        $assetCount = @(Get-ChildItem -LiteralPath $stagedAssets -Filter "*.gif" -File).Count
        if ($assetCount -ne 28) {
            throw "安装数据中的动画数量不正确：$assetCount。"
        }

        if ($hadPreviousInstall) {
            Assert-NoReparsePoints -Root $InstallRoot
            Assert-ProductMarker -Root $InstallRoot
        }

        Stop-InstalledPet -TargetExe (Join-Path $InstallRoot $AppExeName)
        if ($hadPreviousInstall) {
            Move-Item -LiteralPath $InstallRoot -Destination $backupRoot
            $previousInstallMoved = $true
        }
        Move-Item -LiteralPath $stagingRoot -Destination $InstallRoot
        $newInstallPlaced = $true
        $programFilesCommitted = $true

        if (-not $TestMode) {
            New-Item -ItemType Directory -Path $UninstallerRoot -Force | Out-Null
            Copy-Item -LiteralPath $uninstallerSource -Destination $UninstallerPath -Force

            $targetExe = Join-Path $InstallRoot $AppExeName
            if (-not $NoShortcuts) {
                $startMenuFolder = Join-Path $env:APPDATA "Microsoft\Windows\Start Menu\Programs\$AppName"
                New-Item -ItemType Directory -Path $startMenuFolder -Force | Out-Null
                New-Shortcut `
                    -ShortcutPath (Join-Path $startMenuFolder "$AppName.lnk") `
                    -TargetPath $targetExe `
                    -WorkingDirectory $InstallRoot `
                    -Description "打开小熊独立桌宠"
                New-Shortcut `
                    -ShortcutPath (Join-Path $startMenuFolder "卸载$AppName.lnk") `
                    -TargetPath $UninstallerPath `
                    -WorkingDirectory $UninstallerRoot `
                    -Description "卸载小熊独立桌宠"

                $desktopShortcut = Join-Path ([Environment]::GetFolderPath("Desktop")) "$AppName.lnk"
                if ($createDesktopShortcut) {
                    New-Shortcut `
                        -ShortcutPath $desktopShortcut `
                        -TargetPath $targetExe `
                        -WorkingDirectory $InstallRoot `
                        -Description "打开小熊独立桌宠"
                }
                elseif (Test-Path -LiteralPath $desktopShortcut) {
                    Remove-ShortcutIfOwned -ShortcutPath $desktopShortcut -ExpectedTarget $targetExe
                }
            }

            $uninstallKey = "HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\BearCompanionDesktopPet"
            New-Item -Path $uninstallKey -Force | Out-Null
            $estimatedSize = [int][Math]::Ceiling(((Get-ChildItem -LiteralPath $InstallRoot -Recurse -File | Measure-Object -Property Length -Sum).Sum) / 1KB)
            $registryValues = @{
                DisplayName = $AppName
                DisplayVersion = "1.0.0"
                Publisher = "个人桌宠"
                InstallLocation = $InstallRoot
                DisplayIcon = "$targetExe,0"
                UninstallString = '"' + $UninstallerPath + '"'
                NoModify = 1
                NoRepair = 1
                EstimatedSize = $estimatedSize
                InstallDate = (Get-Date -Format "yyyyMMdd")
            }
            foreach ($entry in $registryValues.GetEnumerator()) {
                $type = if ($entry.Key -in @("NoModify", "NoRepair", "EstimatedSize")) { "DWord" } else { "String" }
                New-ItemProperty -Path $uninstallKey -Name $entry.Key -Value $entry.Value -PropertyType $type -Force | Out-Null
            }
        }

    }
    catch {
        if ($programFilesCommitted) {
            $integrationWarning = $_.Exception.Message
        }
        else {
            if (Test-Path -LiteralPath $stagingRoot) {
                Remove-Item -LiteralPath $stagingRoot -Recurse -Force -ErrorAction SilentlyContinue
            }
            if ($newInstallPlaced -and (Test-Path -LiteralPath $InstallRoot)) {
                Remove-Item -LiteralPath $InstallRoot -Recurse -Force -ErrorAction SilentlyContinue
            }
            if ($previousInstallMoved -and (Test-Path -LiteralPath $backupRoot)) {
                Move-Item -LiteralPath $backupRoot -Destination $InstallRoot -ErrorAction SilentlyContinue
            }
            throw
        }
    }

    if ($previousInstallMoved -and (Test-Path -LiteralPath $backupRoot)) {
        try {
            Assert-NoReparsePoints -Root $backupRoot
            Remove-Item -LiteralPath $backupRoot -Recurse -Force
        }
        catch {
            # The new installation is already committed; stale backup cleanup is non-fatal.
        }
    }

    if (-not $Silent) {
        $completionText = "小熊独立桌宠已经安装完成。"
        if (-not [string]::IsNullOrWhiteSpace($integrationWarning)) {
            $completionText += "`n`n程序文件已安装，但快捷方式或卸载登记未完全更新：`n$integrationWarning"
        }
        $completionText += "`n`n是否现在启动？"
        $launchChoice = Show-Message `
            -Text $completionText `
            -Buttons "YesNo" `
            -Icon "Information"
        if ($launchChoice.ToString() -eq "Yes" -and -not $NoLaunch) {
            try {
                Start-Process -FilePath (Join-Path $InstallRoot $AppExeName)
            }
            catch {
                Show-Message -Text "安装已经完成，但桌宠暂时无法启动：`n`n$($_.Exception.Message)" -Icon "Warning" | Out-Null
            }
        }
    }

    exit 0
}
catch {
    $message = "安装失败：`n`n" + $_.Exception.Message
    if ($Silent) {
        Write-Error $message
    }
    else {
        Show-Message -Text $message -Icon "Error" | Out-Null
    }
    exit 1
}
