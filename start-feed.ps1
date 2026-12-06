# Starts Terminal Tickler: hub + bot (hidden), notifier (hidden), and the viewer in Windows Terminal.
# Safe to run again at any time: it stops any copies already running first, so it doubles as "restart".
# Logs: hub.log and notifier.log in this folder.

# Set to $false once the hub runs on the UCS instead (then only the notifier + viewer start here).
$RunHubLocally = $true

$root    = $PSScriptRoot
$pythonw = Join-Path $root ".venv\Scripts\pythonw.exe"
$config  = Join-Path $root "config.toml"

function Fail($msg) {
    (New-Object -ComObject WScript.Shell).Popup($msg, 0, "Terminal Tickler", 16) | Out-Null
    exit 1
}

if (-not (Test-Path $pythonw)) { Fail "Can't find $pythonw`n`nCreate the virtual environment first (README step 3a)." }
if (-not (Test-Path $config))  { Fail "Can't find $config" }

# Stop anything from a previous run.
& (Join-Path $root "stop-feed.ps1") -Quiet

if ($RunHubLocally) {
    $token = [Environment]::GetEnvironmentVariable("DISCORD_TOKEN", "User")
    if (-not $token) { Fail "DISCORD_TOKEN isn't saved yet.`n`nRun this once in PowerShell (with your real token):`n`n[Environment]::SetEnvironmentVariable(`"DISCORD_TOKEN`", `"your-token`", `"User`")" }
    $env:DISCORD_TOKEN = $token
    Start-Process -FilePath $pythonw -WorkingDirectory $root -WindowStyle Hidden -ArgumentList @(
        "`"$root\hub_bot.py`"", "--config", "`"$config`"", "--log-file", "`"$root\hub.log`"")
    Start-Sleep -Seconds 2   # give the hub a moment to open its port
}

Start-Process -FilePath $pythonw -WorkingDirectory $root -WindowStyle Hidden -ArgumentList @(
    "`"$root\notifier.py`"", "--config", "`"$config`"", "--log-file", "`"$root\notifier.log`"")

# Viewer: opens the "Terminal Tickler" Windows Terminal profile in its own window.
# For the bar display later, add e.g.:  "--pos", "0,1440", "--fullscreen"  before "-p".
Start-Process -FilePath "wt.exe" -ArgumentList @("-w", "new", "-p", "`"Terminal Tickler`"")
