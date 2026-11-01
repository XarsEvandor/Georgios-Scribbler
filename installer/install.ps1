<#
.SYNOPSIS
Installs or updates the Georgios Scribbler companion on this Windows PC.

.DESCRIPTION
Downloads the companion and lets uv fetch Python and the libraries, with NVIDIA GPU support when this PC
has an NVIDIA card. Adds Start menu and desktop shortcuts, starts the companion with Windows, and lists an
uninstaller under Settings > Apps. Run it again to update; sessions, settings and models stay put.

Everything lands in one folder, %LOCALAPPDATA%\GeorgiosScribbler: the program in "app", your data beside it.

.EXAMPLE
irm https://github.com/XarsEvandor/Georgios-Scribbler/releases/latest/download/install.ps1 | iex
#>
[CmdletBinding()]
param(
    # A folder or .zip holding the companion. Default: this checkout's companion folder, else the latest release.
    [string]$Source = "",
    # Where the program goes. Default: %LOCALAPPDATA%\GeorgiosScribbler\app
    [string]$InstallDir = "",
    # Skip the NVIDIA libraries even if an NVIDIA card is present.
    [switch]$Cpu,
    # No shortcuts, autostart or Apps entry (for testing).
    [switch]$NoShortcuts,
    # Don't start the companion at the end.
    [switch]$NoLaunch,
    # Don't download the speech and search models now; the companion's page offers them later.
    [switch]$SkipModels
)

$ErrorActionPreference = "Stop"
$ProgressPreference = "SilentlyContinue"  # Invoke-WebRequest crawls in Windows PowerShell with the progress bar on
[Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12

$Repo = "XarsEvandor/Georgios-Scribbler"
$Latest = "https://github.com/$Repo/releases/latest/download"
$Manifest = "$Latest/module.json"
$DataDir = if ($env:GS_DATA_DIR) { $env:GS_DATA_DIR } else { Join-Path $env:LOCALAPPDATA "GeorgiosScribbler" }
if (-not $InstallDir) { $InstallDir = Join-Path $DataDir "app" }

function Step([string]$Text) { Write-Host ""; Write-Host "> $Text" -ForegroundColor Yellow }
function Say([string]$Text) { Write-Host "  $Text" }
function Fail([string]$Text) { Write-Host ""; Write-Host "  $Text" -ForegroundColor Red; throw $Text }

function Get-Port {
    $port = 8765
    $cfg = Join-Path $DataDir "config.json"
    if (Test-Path $cfg) {
        try {
            $json = Get-Content $cfg -Raw | ConvertFrom-Json
            if ($json.server -and $json.server.port) { $port = [int]$json.server.port }
        } catch { }
    }
    return $port
}

function Stop-Companion {
    try {
        Invoke-RestMethod -Method Post -Uri "http://127.0.0.1:$(Get-Port)/local/quit" -TimeoutSec 3 | Out-Null
        Start-Sleep -Seconds 2
    } catch { }
    Get-CimInstance Win32_Process | Where-Object {
        $_.ProcessId -ne $PID -and $_.CommandLine -and $_.CommandLine.Contains($InstallDir)
    } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
}

# Up to 0.2.0 this was George's Scribbler, in %LOCALAPPDATA%\GeorgesScribbler. Remove that program, its
# shortcuts and its registry entries, and move the data over, so an upgrade leaves nothing of the old name.
function Move-Legacy {
    $legacy = Join-Path $env:LOCALAPPDATA "GeorgesScribbler"
    if ($env:GS_DATA_DIR -or -not (Test-Path $legacy)) { return }
    Step "Moving George's Scribbler (the old name) over to Georgios Scribbler"
    $legacyApp = Join-Path $legacy "app"
    Stop-Companion
    Get-CimInstance Win32_Process | Where-Object {
        $_.ProcessId -ne $PID -and $_.CommandLine -and $_.CommandLine.Contains($legacyApp)
    } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
    $programs = [Environment]::GetFolderPath("Programs")
    foreach ($link in (Join-Path $programs "George's Scribbler.lnk"), (Join-Path $programs "Uninstall George's Scribbler.lnk"),
                      (Join-Path ([Environment]::GetFolderPath("Desktop")) "George's Scribbler.lnk")) {
        Remove-Item -LiteralPath $link -Force -ErrorAction SilentlyContinue
    }
    Remove-ItemProperty -Path "HKCU:\Software\Microsoft\Windows\CurrentVersion\Run" -Name "GeorgesScribbler" -ErrorAction SilentlyContinue
    Remove-Item "HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\GeorgesScribbler" -Recurse -Force -ErrorAction SilentlyContinue
    if (Test-Path $legacyApp) { Remove-Item $legacyApp -Recurse -Force }
    if (Test-Path $DataDir) {
        Say "$DataDir already exists, so $legacy stays where it is. Move anything you need from it, then delete it."
        return
    }
    Move-Item -LiteralPath $legacy -Destination $DataDir
    Say "Your sessions, settings and models are now in $DataDir."
}

function New-Shortcut([string]$Path, [string]$Target, [string]$Arguments, [string]$Icon, [string]$Description) {
    $shell = New-Object -ComObject WScript.Shell
    $link = $shell.CreateShortcut($Path)
    $link.TargetPath = $Target
    $link.Arguments = $Arguments
    $link.WorkingDirectory = $InstallDir
    $link.IconLocation = $Icon
    $link.Description = $Description
    $link.Save()
}

# The uninstaller written next to the program. Settings > Apps and the Start menu run it.
$Uninstaller = @'
# Removes Georgios Scribbler: the program, its shortcuts, its start-with-Windows entry and its Apps entry.
# It asks before deleting your data. -Quiet skips the questions (keeps data unless -DeleteData).
param([switch]$Quiet, [switch]$DeleteData)
$ErrorActionPreference = "SilentlyContinue"
$InstallDir = "__INSTALL_DIR__"
$DataDir = "__DATA_DIR__"
$title = "Georgios Scribbler"
Add-Type -AssemblyName System.Windows.Forms
function Ask([string]$Text, [string]$Buttons, [string]$Default = "Button1") {
    return [Windows.Forms.MessageBox]::Show($Text, $title, $Buttons, "Question", $Default)
}
function Size([string]$Path) {
    $bytes = (Get-ChildItem $Path -Recurse -File -Force -ErrorAction SilentlyContinue | Measure-Object Length -Sum).Sum
    if ($bytes -ge 1GB) { return "{0:N1} GB" -f ($bytes / 1GB) }
    return "{0:N0} MB" -f ($bytes / 1MB)
}
function Stop-Companion {
    $port = 8765
    try { $port = [int](Get-Content (Join-Path $DataDir "config.json") -Raw | ConvertFrom-Json).server.port } catch { }
    if (-not $port) { $port = 8765 }
    try { Invoke-RestMethod -Method Post -Uri "http://127.0.0.1:$port/local/quit" -TimeoutSec 3 | Out-Null; Start-Sleep -Seconds 2 } catch { }
    # Anything still running from the program folder: the app, its Python, a model download.
    Get-CimInstance Win32_Process | Where-Object {
        $_.ProcessId -ne $PID -and (
            ($_.ExecutablePath -and $_.ExecutablePath.StartsWith($InstallDir, [StringComparison]::OrdinalIgnoreCase)) -or
            ($_.CommandLine -and $_.CommandLine.Contains($InstallDir) -and $_.Name -notmatch '^powershell')
        )
    } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force }
}
function Remove-Folder([string]$Path) {
    for ($try = 0; $try -lt 5 -and (Test-Path $Path); $try++) {
        Remove-Item $Path -Recurse -Force
        if (Test-Path $Path) { Start-Sleep -Seconds 2; Stop-Companion }
    }
    return -not (Test-Path $Path)
}

$keepData = -not $DeleteData
if (-not $Quiet) {
    if ((Ask "Remove Georgios Scribbler from this PC?" "OKCancel") -ne "OK") { return }
    $data = Size $DataDir
    $answer = Ask ("Also delete your Georgios Scribbler data ($data)?`n`n" +
        "That's your recordings, transcripts, notes, settings and the downloaded speech models, in`n$DataDir`n`n" +
        "Choose No to keep them for a later reinstall. Journals already in Foundry stay either way.") "YesNo" "Button2"
    $keepData = $answer -ne "Yes"
}

Stop-Companion
$programs = [Environment]::GetFolderPath("Programs")
Remove-Item (Join-Path $programs "Georgios Scribbler.lnk") -Force
Remove-Item (Join-Path $programs "Uninstall Georgios Scribbler.lnk") -Force
Remove-Item (Join-Path ([Environment]::GetFolderPath("Desktop")) "Georgios Scribbler.lnk") -Force
Remove-ItemProperty -Path "HKCU:\Software\Microsoft\Windows\CurrentVersion\Run" -Name "GeorgiosScribbler"
Remove-Item "HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\GeorgiosScribbler" -Recurse -Force
Get-ChildItem $env:TEMP -Filter "gs-setup-*" -Directory | Remove-Item -Recurse -Force
Remove-Item (Join-Path $env:TEMP "georgios-scribbler-install.ps1") -Force

$removed = Remove-Folder $InstallDir
if (-not $keepData) { $removed = (Remove-Folder $DataDir) -and $removed }
elseif ((Test-Path $DataDir) -and -not (Get-ChildItem $DataDir -Force)) { Remove-Item $DataDir -Force }

if (-not $Quiet) {
    if (-not $removed) {
        $message = "Some files were in use and stayed behind. Restart Windows, then delete this folder:`n`n" + $(if ($keepData) { $InstallDir } else { $DataDir })
    } elseif ($keepData -and (Test-Path $DataDir)) {
        $message = "Georgios Scribbler is removed. Your data stays in`n$DataDir`n`nDelete that folder whenever you like."
    } else {
        $message = "Georgios Scribbler is removed, with everything it stored."
    }
    [Windows.Forms.MessageBox]::Show($message, $title) | Out-Null
}
if (-not $removed) { exit 1 }
'@

$saved = @{}
foreach ($name in "UV_PROJECT_ENVIRONMENT", "UV_PYTHON_INSTALL_DIR", "UV_CACHE_DIR", "UV_PYTHON_PREFERENCE", "TEMP", "TMP") {
    $saved[$name] = [Environment]::GetEnvironmentVariable($name, "Process")
}
$work = Join-Path $env:TEMP ("gs-setup-" + [guid]::NewGuid().ToString("N"))

try {
    Write-Host "Georgios Scribbler setup" -ForegroundColor Cyan
    Say "Program folder: $InstallDir"
    if (-not [Environment]::Is64BitOperatingSystem) { Fail "Georgios Scribbler needs 64-bit Windows 10 or 11." }
    if ([Environment]::OSVersion.Version.Major -lt 10) { Fail "Georgios Scribbler needs Windows 10 or 11." }
    Move-Legacy
    New-Item -ItemType Directory -Force -Path $InstallDir, $work | Out-Null
    # Temp files from uv and the downloads land in the work folder, which goes at the end.
    $env:TEMP = $work
    $env:TMP = $work

    Step "Closing Georgios Scribbler if it's running"
    Stop-Companion

    Step "Getting uv, the tool that installs Python for Georgios Scribbler"
    $bin = Join-Path $InstallDir "bin"
    $uv = Join-Path $bin "uv.exe"
    if (Test-Path $uv) {
        Say "Already here."
    } else {
        New-Item -ItemType Directory -Force -Path $bin | Out-Null
        $zip = Join-Path $work "uv.zip"
        Invoke-WebRequest "https://github.com/astral-sh/uv/releases/latest/download/uv-x86_64-pc-windows-msvc.zip" -OutFile $zip -UseBasicParsing
        Expand-Archive $zip -DestinationPath (Join-Path $work "uv") -Force
        $found = Get-ChildItem (Join-Path $work "uv") -Recurse -Filter "uv.exe" | Select-Object -First 1
        if (-not $found) { Fail "The uv download didn't contain uv.exe." }
        Copy-Item $found.FullName $uv -Force
        Say "Done."
    }

    Step "Getting Georgios Scribbler"
    if (-not $Source) {
        $checkout = if ($PSScriptRoot) { Join-Path $PSScriptRoot "..\companion" } else { "" }
        if ($checkout -and (Test-Path (Join-Path $checkout "pyproject.toml"))) {
            $Source = (Resolve-Path $checkout).Path
        } else {
            $Source = "$Latest/georgios-scribbler-companion.zip"
        }
    }
    if ($Source -match '^https?://') {
        Say "Downloading $Source"
        $zip = Join-Path $work "companion.zip"
        Invoke-WebRequest $Source -OutFile $zip -UseBasicParsing
        $Source = $zip
    }
    if ($Source.EndsWith(".zip")) {
        Expand-Archive $Source -DestinationPath (Join-Path $work "companion") -Force
        $from = (Get-ChildItem (Join-Path $work "companion") -Recurse -Filter "pyproject.toml" | Select-Object -First 1).DirectoryName
    } else {
        $from = $Source
    }
    if (-not $from -or -not (Test-Path (Join-Path $from "pyproject.toml"))) { Fail "Couldn't find the companion in $Source." }
    $src = Join-Path $InstallDir "companion"
    if (Test-Path $src) { Remove-Item $src -Recurse -Force }
    robocopy $from $src /E /XD .venv __pycache__ .pytest_cache /NFL /NDL /NJH /NJS /NP | Out-Null
    if ($LASTEXITCODE -ge 8) { Fail "Copying the companion failed (robocopy code $LASTEXITCODE)." }
    $version = (Select-String -Path (Join-Path $src "pyproject.toml") -Pattern '^version\s*=\s*"([^"]+)"').Matches[0].Groups[1].Value
    Say "Version $version"

    $extras = @()
    if ($Cpu) {
        Say "Skipping GPU support, as asked."
    } else {
        $nvidia = Get-CimInstance Win32_VideoController -ErrorAction SilentlyContinue | Where-Object { $_.Name -match "NVIDIA" } | Select-Object -First 1
        if ($nvidia) {
            Say "Found $($nvidia.Name). Adding GPU support for fast transcription."
            $extras = @("--extra", "cuda")
        } else {
            Say "No NVIDIA graphics card found. Speech recognition will run on the processor."
        }
    }

    Step "Installing Python and the libraries. This takes a few minutes the first time."
    $env:UV_PROJECT_ENVIRONMENT = Join-Path $InstallDir "env"
    $env:UV_PYTHON_INSTALL_DIR = Join-Path $InstallDir "python"
    $env:UV_CACHE_DIR = Join-Path $InstallDir "cache"
    $env:UV_PYTHON_PREFERENCE = "only-managed"  # use uv's own Python, whatever else this PC has
    # uv reports progress on stderr. Windows PowerShell turns redirected stderr into errors, so judge uv by
    # its exit code alone.
    $ErrorActionPreference = "Continue"
    # Python goes inside the program folder, without launchers on PATH or a Windows registry entry,
    # so nothing outside the folder needs cleaning up later.
    & $uv python install 3.12 --no-bin --no-registry
    $uvExit = $LASTEXITCODE
    if ($uvExit -eq 0) {
        & $uv sync --project $src --frozen --no-dev --python 3.12 @extras
        $uvExit = $LASTEXITCODE
    }
    $ErrorActionPreference = "Stop"
    if ($uvExit -ne 0) { Fail "Installing the libraries failed. Check the internet connection and run the installer again." }
    $app = Join-Path $InstallDir "env\Scripts\scribbler-app.exe"
    if (-not (Test-Path $app)) { Fail "The install finished but $app is missing." }
    $icon = Join-Path $src "src\scribbler\static\icon.ico"

    $modelsReady = $false
    if ($SkipModels) {
        Say "Skipping the model downloads, as asked."
    } else {
        Step "Downloading the speech model that suits this PC, and the search model"
        Say "The best speech model is 3.1 GB. This happens once; updates keep it."
        $ErrorActionPreference = "Continue"
        & (Join-Path $InstallDir "env\Scripts\scribbler.exe") download-models
        $modelsReady = $LASTEXITCODE -eq 0
        $ErrorActionPreference = "Stop"
        if (-not $modelsReady) {
            Write-Host "  The download didn't finish. Georgios Scribbler's page offers it again." -ForegroundColor Yellow
        }
    }

    $uninstallScript = Join-Path $InstallDir "uninstall.ps1"
    $Uninstaller.Replace("__INSTALL_DIR__", $InstallDir).Replace("__DATA_DIR__", $DataDir) | Set-Content -Path $uninstallScript -Encoding UTF8
    # Hidden console: the uninstaller talks through dialog boxes.
    $uninstallArgs = "-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File `"$uninstallScript`""

    if ($NoShortcuts) {
        Say "Skipping shortcuts, autostart and the Apps entry, as asked."
    } else {
        Step "Adding shortcuts and starting with Windows"
        $programs = [Environment]::GetFolderPath("Programs")
        $about = "Transcribes your Foundry sessions and writes the campaign notes"
        New-Shortcut (Join-Path $programs "Georgios Scribbler.lnk") $app "" $icon $about
        New-Shortcut (Join-Path ([Environment]::GetFolderPath("Desktop")) "Georgios Scribbler.lnk") $app "" $icon $about
        New-Shortcut (Join-Path $programs "Uninstall Georgios Scribbler.lnk") "powershell.exe" $uninstallArgs $icon "Remove Georgios Scribbler"
        Set-ItemProperty -Path "HKCU:\Software\Microsoft\Windows\CurrentVersion\Run" -Name "GeorgiosScribbler" -Value "`"$app`" --background"
        $key = "HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\GeorgiosScribbler"
        New-Item -Path $key -Force | Out-Null
        $sizeKb = [int]((Get-ChildItem $InstallDir -Recurse -File -ErrorAction SilentlyContinue | Measure-Object Length -Sum).Sum / 1KB)
        $values = @{
            DisplayName = "Georgios Scribbler"; DisplayVersion = $version; Publisher = "Georgios Scribbler"
            DisplayIcon = $icon; InstallLocation = $InstallDir; URLInfoAbout = "https://github.com/$Repo"
            UninstallString = "powershell.exe $uninstallArgs"
        }
        foreach ($k in $values.Keys) { Set-ItemProperty -Path $key -Name $k -Value $values[$k] }
        foreach ($k in "NoModify", "NoRepair") { Set-ItemProperty -Path $key -Name $k -Value 1 -Type DWord }
        Set-ItemProperty -Path $key -Name "EstimatedSize" -Value $sizeKb -Type DWord
        Say "Start menu and desktop: Georgios Scribbler. It also starts with Windows, behind the feather icon by the clock."
    }

    if (-not $NoLaunch) {
        Step "Starting Georgios Scribbler"
        Start-Process -FilePath $app
        Say "Its page opens in your browser in a moment."
    }

    Write-Host ""
    Write-Host "Georgios Scribbler $version is installed." -ForegroundColor Green
    Write-Host ""
    if ($modelsReady) {
        Write-Host "  Next, on the page that opens in your browser: sign in to Claude, if it isn't already."
    } else {
        Write-Host "  Next, on the page that opens in your browser: download the speech model and sign in to Claude."
    }
    Write-Host "  Then in Foundry: Add-on Modules > Install Module, paste this Manifest URL, and click Install:"
    Write-Host "    $Manifest" -ForegroundColor Cyan
    Write-Host "  Enable the module in your world; the setup wizard there connects everything with one click."
} finally {
    foreach ($name in $saved.Keys) { [Environment]::SetEnvironmentVariable($name, $saved[$name], "Process") }
    Remove-Item $work -Recurse -Force -ErrorAction SilentlyContinue
}
