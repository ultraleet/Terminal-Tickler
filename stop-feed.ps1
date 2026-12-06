# Stops every Terminal Tickler program started from this folder (hub, notifier, viewer).
param([switch]$Quiet)

$root = $PSScriptRoot
$all  = @(Get-CimInstance Win32_Process -Filter "Name = 'python.exe' OR Name = 'pythonw.exe'")

# Processes started from this folder's venv or running this folder's scripts...
$ours = @($all | Where-Object {
    ($_.ExecutablePath -and $_.ExecutablePath -like "$root\*") -or
    ($_.CommandLine -and (
        $_.CommandLine -like "*$root\hub_bot.py*" -or
        $_.CommandLine -like "*$root\notifier.py*"))
})
# ...plus their children (the venv's python.exe hands off to the real interpreter as a child process).
$ids  = $ours.ProcessId
$ours += @($all | Where-Object { $ids -contains $_.ParentProcessId -and $ids -notcontains $_.ProcessId })

foreach ($p in $ours) {
    Stop-Process -Id $p.ProcessId -Force -ErrorAction SilentlyContinue
}

if (-not $Quiet) {
    (New-Object -ComObject WScript.Shell).Popup("Stopped Terminal Tickler ($($ours.Count) process(es)).", 3, "Terminal Tickler", 64) | Out-Null
}
