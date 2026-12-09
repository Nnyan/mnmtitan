<#
.SYNOPSIS
  Installs the Monsters & Memories hand-drawn atlas on Windows and keeps it up to date.

.DESCRIPTION
  Checks for Python 3.10+, Git and Edge/Chrome (installs what's missing with winget), creates a private Python
  environment in .venv, builds the atlas, adds Desktop / Start menu shortcuts, and schedules a daily update check.
  Nothing needs administrator rights except installing Git/Python if they're missing (winget may ask).

.EXAMPLE
  .\install.cmd                 # normal install (double-click install.cmd)
  .\install.ps1 -Yes -NoPdf     # unattended, skip print PDFs
  .\install.ps1 -Uninstall      # remove the scheduled task and shortcuts
  .\install.ps1 -WikiSync mnmtitan@203.0.113.5 -WikiSyncServerDir /home/mnmtitan/mnmtitan
                                # also send this PC's wiki cache to a server weekly (see README, Hosting)
#>
[CmdletBinding()]
param(
  [switch]$Yes,            # accept defaults, ask nothing
  [switch]$NoPdf,          # don't make print PDFs (much faster builds)
  [switch]$NoSchedule,     # don't add the daily update task
  [switch]$NoShortcut,     # don't add Desktop / Start menu shortcuts
  [switch]$SkipBuild,      # set everything up but don't build yet
  [string]$UpdateTime = '06:30',
  [string]$WikiSync,                                        # user@server to send the wiki cache to weekly
  [string]$WikiSyncServerDir = '~/mnmtitan',                # the project folder on that server
  [string]$WikiSyncKey = (Join-Path $HOME '.ssh\mnmtitan_wiki_sync'),
  [string]$WikiSyncDay = 'Sunday',
  [string]$WikiSyncTime = '05:00',
  [switch]$Uninstall
)
$ErrorActionPreference = 'Stop'
$Root = $PSScriptRoot
Set-Location $Root
$TaskName = 'MnM Titan update'
$SyncTask = 'MnM Titan wiki sync'
$StartMenu = Join-Path ([Environment]::GetFolderPath('Programs')) 'MnM Titan'
$DesktopLnk = Join-Path ([Environment]::GetFolderPath('Desktop')) 'MnM Titan.lnk'
$Venv = Join-Path $Root '.venv'
$VPy = Join-Path $Venv 'Scripts\python.exe'
$VPyw = Join-Path $Venv 'Scripts\pythonw.exe'

function Say($msg, $color = 'Gray') { Write-Host $msg -ForegroundColor $color }
function Step($msg) { Write-Host ''; Write-Host "== $msg" -ForegroundColor Cyan }
function Ask($question, $default = $true) {
  if ($Yes) { return $default }
  $hint = if ($default) { '[Y/n]' } else { '[y/N]' }
  $a = Read-Host "$question $hint"
  if ([string]::IsNullOrWhiteSpace($a)) { return $default }
  return $a.Trim().ToLower().StartsWith('y')
}
function Refresh-Path {
  $env:Path = [Environment]::GetEnvironmentVariable('Path', 'Machine') + ';' + [Environment]::GetEnvironmentVariable('Path', 'User')
}
function Have-Winget { [bool](Get-Command winget -ErrorAction SilentlyContinue) }
function Winget-Install($id, $what) {
  if (-not (Have-Winget)) {
    Say "winget isn't available, so $what can't be installed automatically." 'Yellow'
    return $false
  }
  Say "Installing $what with winget..."
  & winget install -e --id $id --accept-source-agreements --accept-package-agreements --silent | Out-Host
  Refresh-Path
  return $true
}

# ------------------------------------------------------------------ uninstall
if ($Uninstall) {
  Step 'Removing MnM Titan scheduled task and shortcuts'
  foreach ($t in $TaskName, $SyncTask) {
    if (Get-ScheduledTask -TaskName $t -ErrorAction SilentlyContinue) {
      Unregister-ScheduledTask -TaskName $t -Confirm:$false; Say "Scheduled task '$t' removed."
    }
  }
  foreach ($p in @($DesktopLnk, $StartMenu)) { if (Test-Path $p) { Remove-Item $p -Recurse -Force; Say "Removed $p" } }
  if (Ask "Also delete the built maps, downloaded data and Python environment (out, src, .venv, logs)?" $false) {
    foreach ($d in 'out', 'src', '.venv', 'logs') { if (Test-Path $d) { Remove-Item $d -Recurse -Force; Say "Deleted $d" } }
  }
  Say 'Done. You can delete this folder to remove everything.' 'Green'
  return
}

Say 'Monsters & Memories hand-drawn atlas - installer' 'Green'
Say "Folder: $Root"

# ------------------------------------------------------------------ Python
Step 'Checking Python (3.10 or newer)'
function Find-Python {
  $cands = @(@('py', '-3'), @('python'), @('python3'))
  $cands += Get-ChildItem "$env:LOCALAPPDATA\Programs\Python\Python3*\python.exe", "$env:ProgramFiles\Python3*\python.exe" -ErrorAction SilentlyContinue |
    Sort-Object FullName -Descending | ForEach-Object { , @($_.FullName) }
  foreach ($c in $cands) {
    $exe = $c[0]; $pyArgs = @($c | Select-Object -Skip 1)
    if (-not (Get-Command $exe -ErrorAction SilentlyContinue) -and -not (Test-Path $exe)) { continue }
    try {
      $out = & $exe @pyArgs -c "import sys;print(sys.executable);print(sys.version_info[0]*100+sys.version_info[1])" 2>$null
      if ($LASTEXITCODE -eq 0 -and $out.Count -ge 2 -and [int]$out[1] -ge 310) { return $out[0] }
    } catch {}
  }
  return $null
}
$Py = Find-Python
if (-not $Py) {
  Say 'Python 3.10+ not found.' 'Yellow'
  if ((Ask 'Install Python 3.12 now?') -and (Winget-Install 'Python.Python.3.12' 'Python 3.12')) { $Py = Find-Python }
  if (-not $Py) {
    Say 'Please install Python from https://www.python.org/downloads/ (tick "Add python.exe to PATH"), then run this installer again.' 'Red'
    Start-Process 'https://www.python.org/downloads/'
    exit 1
  }
}
Say "Using Python: $Py" 'Green'

# ------------------------------------------------------------------ Git
Step 'Checking Git'
function Find-Git {
  $g = Get-Command git -ErrorAction SilentlyContinue
  if ($g) { return $g.Source }
  foreach ($p in "$env:ProgramFiles\Git\cmd\git.exe", "$env:LOCALAPPDATA\Programs\Git\cmd\git.exe") { if (Test-Path $p) { return $p } }
  return $null
}
$Git = Find-Git
if (-not $Git) {
  Say 'Git not found (needed to download and update the map data).' 'Yellow'
  if ((Ask 'Install Git now?') -and (Winget-Install 'Git.Git' 'Git')) { $Git = Find-Git }
  if (-not $Git) {
    Say 'Please install Git from https://git-scm.com/downloads, then run this installer again.' 'Red'
    Start-Process 'https://git-scm.com/downloads'
    exit 1
  }
}
$GitDir = Split-Path $Git
if (-not (($env:Path -split ';') -contains $GitDir)) { $env:Path = "$GitDir;$env:Path" }
Say "Using Git: $Git" 'Green'

# ------------------------------------------------------------------ Browser (for PNG / PDF export)
Step 'Checking for Edge or Chrome (used to make PNGs and PDFs)'
$Browser = @("${env:ProgramFiles(x86)}\Microsoft\Edge\Application\msedge.exe", "$env:ProgramFiles\Microsoft\Edge\Application\msedge.exe",
  "$env:ProgramFiles\Google\Chrome\Application\chrome.exe", "$env:LOCALAPPDATA\Google\Chrome\Application\chrome.exe") |
  Where-Object { Test-Path $_ } | Select-Object -First 1
if ($Browser) { Say "Found: $Browser" 'Green' }
else {
  Say 'Neither Edge nor Chrome was found.' 'Yellow'
  if ((Ask 'Install Google Chrome now? (otherwise PNG/PDF export is skipped)') -and (Winget-Install 'Google.Chrome' 'Google Chrome')) { $Browser = 'chrome' }
  else { $NoPdf = $true }
}

# ------------------------------------------------------------------ Python environment
Step 'Setting up the private Python environment (.venv)'
if (-not (Test-Path $VPy)) { & $Py -m venv $Venv; if ($LASTEXITCODE) { throw 'Could not create .venv' } }
& $VPy -m pip install --disable-pip-version-check -q --upgrade pip | Out-Host
& $VPy -m pip install --disable-pip-version-check -q --upgrade -r (Join-Path $Root 'requirements.txt') | Out-Host
if ($LASTEXITCODE) { throw 'Installing the Python packages failed (see above).' }
Say 'Python packages are up to date.' 'Green'

# ------------------------------------------------------------------ settings
Step 'Settings'
$cfgPath = Join-Path $Root 'atlas.config.json'
$cfg = if (Test-Path $cfgPath) { Get-Content $cfgPath -Raw | ConvertFrom-Json } else { [pscustomobject]@{} }
$wantPdf = -not $NoPdf
if (-not $NoPdf -and -not $Yes) { $wantPdf = Ask 'Make print-ready PDFs too? (adds 20-40 minutes to each full rebuild)' $true }
$cfg | Add-Member -Force pdf $wantPdf
$cfg | Add-Member -Force png ([bool]$Browser)
if (-not $cfg.PSObject.Properties['papers']) { $cfg | Add-Member papers @('letter', 'a4', 'tabloid', 'a3') }
if (-not $cfg.PSObject.Properties['drops']) { $cfg | Add-Member drops $true }
if ($WikiSync) { $cfg | Add-Member -Force wiki_push ([pscustomobject]@{ target = $WikiSync; key = ($WikiSyncKey.Replace('\', '/')) }) }
[IO.File]::WriteAllText($cfgPath, ($cfg | ConvertTo-Json), (New-Object Text.UTF8Encoding $false))   # no BOM
Say "Saved $cfgPath (PDFs: $wantPdf)"

# ------------------------------------------------------------------ first build
if (-not $SkipBuild) {
  Step 'Building the atlas (downloads the latest map and wiki data first)'
  if ($wantPdf) { Say 'This first build includes PDFs and can take 30-60 minutes. You can keep working meanwhile.' 'Yellow' }
  & $VPy (Join-Path $Root 'build.py')
  if ($LASTEXITCODE) { throw 'The build failed (see above). Fix the problem and run the installer again.' }
}

# ------------------------------------------------------------------ shortcuts
if (-not $NoShortcut) {
  Step 'Adding shortcuts'
  $sh = New-Object -ComObject WScript.Shell
  function New-Lnk($path, $target, $argsLine, $desc, $icon) {
    $l = $sh.CreateShortcut($path); $l.TargetPath = $target; $l.Arguments = $argsLine; $l.WorkingDirectory = $Root
    $l.Description = $desc; if ($icon) { $l.IconLocation = $icon }; $l.Save()
  }
  New-Item -ItemType Directory -Force $StartMenu | Out-Null
  $index = Join-Path $Root 'out\index.html'
  $mapIcon = "$env:SystemRoot\System32\shell32.dll,13"
  New-Lnk $DesktopLnk $index '' 'Monsters & Memories hand-drawn atlas' $mapIcon
  New-Lnk (Join-Path $StartMenu 'MnM Titan.lnk') $index '' 'Monsters & Memories hand-drawn atlas' $mapIcon
  New-Lnk (Join-Path $StartMenu 'Update MnM Titan now.lnk') $VPy "`"$Root\build.py`" --update" 'Check for new map and wiki data and rebuild' "$env:SystemRoot\System32\shell32.dll,238"
  New-Lnk (Join-Path $StartMenu 'MnM Titan update log.lnk') (Join-Path $Root 'logs\update.log') '' 'What the daily update did' ''
  New-Lnk (Join-Path $StartMenu 'Uninstall MnM Titan.lnk') 'powershell.exe' "-NoProfile -ExecutionPolicy Bypass -File `"$Root\install.ps1`" -Uninstall" 'Remove the scheduled update and shortcuts' ''
  New-Item -ItemType Directory -Force (Join-Path $Root 'logs') | Out-Null
  if (-not (Test-Path (Join-Path $Root 'logs\update.log'))) { Set-Content (Join-Path $Root 'logs\update.log') 'No update has run yet.' }
  Say 'Desktop: "MnM Titan"   Start menu: MnM Titan folder' 'Green'
}

# ------------------------------------------------------------------ daily update check
if (-not $NoSchedule) {
  Step "Scheduling a daily update check ($UpdateTime, and 15 minutes after you sign in)"
  $action = New-ScheduledTaskAction -Execute $VPyw -Argument "`"$Root\build.py`" --update --log" -WorkingDirectory $Root
  $daily = New-ScheduledTaskTrigger -Daily -At $UpdateTime
  $logon = New-ScheduledTaskTrigger -AtLogOn -User "$env:USERDOMAIN\$env:USERNAME"
  $logon.Delay = 'PT15M'
  $settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -RunOnlyIfNetworkAvailable -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries -ExecutionTimeLimit (New-TimeSpan -Hours 3) -MultipleInstances IgnoreNew
  $principal = New-ScheduledTaskPrincipal -UserId "$env:USERDOMAIN\$env:USERNAME" -LogonType Interactive -RunLevel Limited
  Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $daily, $logon -Settings $settings -Principal $principal `
    -Description 'Checks the MnM Atlas map data, the Monsters and Memories Wiki and this project for updates, and rebuilds the atlas if anything changed.' -Force | Out-Null
  Say "Scheduled task '$TaskName' added (Task Scheduler > Task Scheduler Library)." 'Green'
}

# ------------------------------------------------------------------ weekly wiki sync to a server
if ($WikiSync) {
  Step "Setting up the weekly wiki sync to $WikiSync ($WikiSyncDay $WikiSyncTime)"
  $sshKeygen = (Get-Command ssh-keygen -ErrorAction SilentlyContinue).Source
  if (-not $sshKeygen -or -not (Get-Command ssh -ErrorAction SilentlyContinue)) {
    throw "The OpenSSH client is missing. Add it in Settings > System > Optional features > 'OpenSSH Client', then run this again."
  }
  if (-not (Test-Path $WikiSyncKey)) {
    New-Item -ItemType Directory -Force (Split-Path $WikiSyncKey) | Out-Null
    # Start-Process keeps the empty passphrase ("") intact in both Windows PowerShell and PowerShell 7
    $kg = Start-Process $sshKeygen -ArgumentList "-t ed25519 -N `"`" -C mnmtitan-wiki-sync@$env:COMPUTERNAME -f `"$WikiSyncKey`" -q" `
      -NoNewWindow -Wait -PassThru
    if ($kg.ExitCode) { throw 'Could not create the SSH key.' }
    Say "Created key $WikiSyncKey"
  }
  $pub = (Get-Content "$WikiSyncKey.pub" -Raw).Trim()
  $action = New-ScheduledTaskAction -Execute $VPyw -Argument "`"$Root\build.py`" --wiki-sync --log" -WorkingDirectory $Root
  $weekly = New-ScheduledTaskTrigger -Weekly -DaysOfWeek $WikiSyncDay -At $WikiSyncTime
  $settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -RunOnlyIfNetworkAvailable -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries -ExecutionTimeLimit (New-TimeSpan -Hours 1) -MultipleInstances IgnoreNew
  $principal = New-ScheduledTaskPrincipal -UserId "$env:USERDOMAIN\$env:USERNAME" -LogonType Interactive -RunLevel Limited
  Register-ScheduledTask -TaskName $SyncTask -Action $action -Trigger $weekly -Settings $settings -Principal $principal `
    -Description "Refreshes the Monsters and Memories Wiki cache and sends it to $WikiSync." -Force | Out-Null
  Say "Scheduled task '$SyncTask' added." 'Green'
  if (-not $NoShortcut) {
    New-Item -ItemType Directory -Force $StartMenu | Out-Null
    $l = (New-Object -ComObject WScript.Shell).CreateShortcut((Join-Path $StartMenu 'Send wiki data to server now.lnk'))
    $l.TargetPath = $VPy; $l.Arguments = "`"$Root\build.py`" --wiki-sync"; $l.WorkingDirectory = $Root; $l.Save()
  }
  Write-Host ''
  Say 'One step on the server: add this line to the atlas user''s ~/.ssh/authorized_keys' 'Yellow'
  Say '(it lets this key send the wiki cache and nothing else):' 'Yellow'
  Write-Host ''
  Write-Host "command=`"$WikiSyncServerDir/.venv/bin/python $WikiSyncServerDir/tools/receive_wiki_cache.py`",restrict $pub"
  Write-Host ''
  Say 'and set "wiki_online": false in the server''s atlas.config.json.' 'Yellow'
  if (-not $Yes -and (Ask 'Is the key on the server already? Send the wiki cache now to test?' $false)) {
    & $VPy (Join-Path $Root 'build.py') --wiki-sync
    if ($LASTEXITCODE) { Say 'The test send failed; see above. The weekly task will keep trying.' 'Yellow' } else { Say 'Sent.' 'Green' }
  }
}

Write-Host ''
Say 'All set!' 'Green'
Say "Open the atlas:  $Root\out\index.html  (or the 'MnM Titan' shortcut)"
Say 'It checks for new data every day; see logs\update.log for what it did.'
if (-not $Yes -and -not $SkipBuild -and (Test-Path (Join-Path $Root 'out\index.html')) -and (Ask 'Open the atlas now?')) { Start-Process (Join-Path $Root 'out\index.html') }
