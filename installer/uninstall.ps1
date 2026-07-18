param(
    [string]$InstallRoot = "",
    [switch]$Silent,
    [switch]$KeepData,
    [switch]$NoShortcuts,
    [switch]$TestMode
)

$ErrorActionPreference = "Stop"
$AppName = "小熊独立桌宠"
$AppExeName = "$AppName.exe"
$DefaultInstallRoot = Join-Path $env:LOCALAPPDATA "Programs\$AppName"
$StateRoot = Join-Path $env:LOCALAPPDATA "BearCompanionDesktopPet"
$UninstallerRoot = Join-Path $StateRoot "Installer"

function Show-Message {
    param(
        [string]$Text,
        [string]$Title = "卸载$AppName",
        [string]$Buttons = "OK",
        [string]$Icon = "Information"
    )
    Add-Type -AssemblyName System.Windows.Forms
    $buttonValue = [Enum]::Parse([System.Windows.Forms.MessageBoxButtons], $Buttons)
    $iconValue = [Enum]::Parse([System.Windows.Forms.MessageBoxIcon], $Icon)
    return [System.Windows.Forms.MessageBox]::Show($Text, $Title, $buttonValue, $iconValue)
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
                throw "无法关闭正在运行的小熊桌宠，请先右键退出后再卸载。"
            }
        }
    }
}

function Assert-ProductMarker {
    param([string]$Root)
    $markerPath = Join-Path $Root ".bearpet-install.json"
    if (-not (Test-Path -LiteralPath $markerPath -PathType Leaf)) {
        throw "安装目录缺少产品标记，为避免误删其他文件已停止卸载。"
    }
    try {
        $marker = Get-Content -LiteralPath $markerPath -Raw | ConvertFrom-Json
    }
    catch {
        throw "安装目录的产品标记无法读取，为避免误删已停止卸载。"
    }
    if ($marker.app_id -ne "BearCompanionDesktopPet") {
        throw "安装目录不属于本桌宠，为避免误删已停止卸载。"
    }
}

function Assert-NoReparsePoints {
    param([string]$Root)
    if (-not (Test-Path -LiteralPath $Root)) {
        return
    }
    $items = @((Get-Item -LiteralPath $Root -Force)) + @(Get-ChildItem -LiteralPath $Root -Recurse -Force)
    foreach ($item in $items) {
        if (($item.Attributes -band [System.IO.FileAttributes]::ReparsePoint) -ne 0) {
            throw "待删除目录中存在链接或重定向项目，为避免误删已停止卸载。"
        }
    }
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
        $actualTarget = [System.IO.Path]::GetFullPath($shortcut.TargetPath)
        $expectedFullPath = [System.IO.Path]::GetFullPath($ExpectedTarget)
        if ($actualTarget -eq $expectedFullPath) {
            Remove-Item -LiteralPath $ShortcutPath -Force
        }
    }
    catch {
        return
    }
}

try {
    if ([string]::IsNullOrWhiteSpace($InstallRoot)) {
        $InstallRoot = $DefaultInstallRoot
    }
    $InstallRoot = [System.IO.Path]::GetFullPath($InstallRoot)
    $defaultFullPath = [System.IO.Path]::GetFullPath($DefaultInstallRoot)
    if (-not $TestMode -and $InstallRoot -ne $defaultFullPath) {
        throw "正式卸载只允许清理小熊桌宠的默认安装目录。"
    }
    if ($TestMode) {
        $testParent = [System.IO.Path]::GetFullPath((Split-Path -Parent $InstallRoot))
        $safeTestParent = [System.IO.Path]::GetFullPath($env:TEMP)
        if ($testParent -ne $safeTestParent -or [System.IO.Path]::GetFileName($InstallRoot) -notlike "BearPetInstallerQA*") {
            throw "测试卸载目录不符合安全限制。"
        }
    }

    $removeCompanionData = $false
    if (-not $Silent) {
        $confirm = Show-Message `
            -Text "确认卸载小熊独立桌宠吗？" `
            -Buttons "YesNo" `
            -Icon "Question"
        if ($confirm.ToString() -ne "Yes") {
            exit 0
        }

        if (-not $KeepData) {
            $dataChoice = Show-Message `
                -Text "是否同时删除陪伴值、最后互动时间和桌宠位置？`n`n选择“否”会保留这些记录，以后重装仍可继续。" `
                -Buttons "YesNo" `
                -Icon "Question"
            $removeCompanionData = $dataChoice.ToString() -eq "Yes"
        }
    }

    Stop-InstalledPet -TargetExe (Join-Path $InstallRoot $AppExeName)

    if (Test-Path -LiteralPath $InstallRoot) {
        Assert-NoReparsePoints -Root $InstallRoot
        Assert-ProductMarker -Root $InstallRoot
        Remove-Item -LiteralPath $InstallRoot -Recurse -Force
        if (Test-Path -LiteralPath $InstallRoot) {
            throw "程序文件未能完全删除，请关闭占用文件的程序后重试。"
        }
    }

    if (-not $TestMode) {
        $desktopShortcut = Join-Path ([Environment]::GetFolderPath("Desktop")) "$AppName.lnk"
        $startMenuFolder = Join-Path $env:APPDATA "Microsoft\Windows\Start Menu\Programs\$AppName"
        if (-not $NoShortcuts) {
            Remove-ShortcutIfOwned -ShortcutPath $desktopShortcut -ExpectedTarget (Join-Path $InstallRoot $AppExeName)
            Remove-ShortcutIfOwned -ShortcutPath (Join-Path $startMenuFolder "$AppName.lnk") -ExpectedTarget (Join-Path $InstallRoot $AppExeName)
            Remove-ShortcutIfOwned -ShortcutPath (Join-Path $startMenuFolder "卸载$AppName.lnk") -ExpectedTarget (Join-Path $UninstallerRoot "卸载小熊独立桌宠.exe")
            if (Test-Path -LiteralPath $startMenuFolder -PathType Container) {
                if (@(Get-ChildItem -LiteralPath $startMenuFolder -Force).Count -eq 0) {
                    Remove-Item -LiteralPath $startMenuFolder -Force
                }
            }
        }
        $uninstallKey = "HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\BearCompanionDesktopPet"
        if (Test-Path -LiteralPath $uninstallKey) {
            Remove-Item -LiteralPath $uninstallKey -Recurse -Force
        }
    }

    if ($TestMode) {
        # The test installation is already removed synchronously above.
    }
    else {
        $cleanupTarget = if ($removeCompanionData) { $StateRoot } else { $UninstallerRoot }
        Assert-NoReparsePoints -Root $cleanupTarget
        $parentPid = 0
        try {
            $parentPid = [int](Get-CimInstance Win32_Process -Filter "ProcessId = $PID").ParentProcessId
        }
        catch {
            $parentPid = 0
        }

        $cleanupScript = Join-Path $env:TEMP ("BearPetCleanup-" + [Guid]::NewGuid().ToString("N") + ".ps1")
        @'
param(
    [int]$ParentPid,
    [string]$CleanupTarget,
    [string]$CleanupScript
)
if ($ParentPid -gt 0) {
    Wait-Process -Id $ParentPid -ErrorAction SilentlyContinue
}
else {
    Start-Sleep -Seconds 5
}
for ($attempt = 0; $attempt -lt 120; $attempt++) {
    try {
        if (Test-Path -LiteralPath $CleanupTarget) {
            Remove-Item -LiteralPath $CleanupTarget -Recurse -Force -ErrorAction Stop
        }
        break
    }
    catch {
        Start-Sleep -Seconds 1
    }
}
Remove-Item -LiteralPath $CleanupScript -Force -ErrorAction SilentlyContinue
'@ | Set-Content -LiteralPath $cleanupScript -Encoding UTF8

        $argumentLine = "-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File `"$cleanupScript`" -ParentPid $parentPid -CleanupTarget `"$cleanupTarget`" -CleanupScript `"$cleanupScript`""
    }

    if (-not $Silent) {
        $suffix = if ($removeCompanionData) { "陪伴记录也已删除。" } else { "陪伴记录已保留。" }
        Show-Message -Text "小熊独立桌宠已卸载。`n`n$suffix" | Out-Null
    }
    if (-not $TestMode) {
        Start-Process -FilePath "powershell.exe" -ArgumentList $argumentLine -WindowStyle Hidden | Out-Null
    }
    exit 0
}
catch {
    $message = "卸载失败：`n`n" + $_.Exception.Message
    if ($Silent) {
        Write-Error $message
    }
    else {
        Show-Message -Text $message -Icon "Error" | Out-Null
    }
    exit 1
}
