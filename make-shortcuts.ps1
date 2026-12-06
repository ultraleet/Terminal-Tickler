# One-time: puts "Terminal Tickler" and "Stop Terminal Tickler" shortcuts on your desktop.
# Add -Startup to also start the feed automatically when you log in.
param([switch]$Startup)

$root  = $PSScriptRoot
$shell = New-Object -ComObject WScript.Shell
$ps    = "$env:SystemRoot\System32\WindowsPowerShell\v1.0\powershell.exe"

function New-Shortcut($path, $script, $description) {
    $s = $shell.CreateShortcut($path)
    $s.TargetPath       = $ps
    $s.Arguments        = "-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File `"$root\$script`""
    $s.WorkingDirectory = $root
    $s.IconLocation     = "$root\terminal-tickler.ico"
    $s.Description      = $description
    $s.Save()
    Write-Host "Created $path"
}

$desktop = [Environment]::GetFolderPath("Desktop")
New-Shortcut "$desktop\Terminal Tickler.lnk"      "start-feed.ps1" "Start (or restart) Terminal Tickler"
New-Shortcut "$desktop\Stop Terminal Tickler.lnk" "stop-feed.ps1"  "Stop Terminal Tickler"

if ($Startup) {
    New-Shortcut "$([Environment]::GetFolderPath('Startup'))\Terminal Tickler.lnk" "start-feed.ps1" "Start Terminal Tickler at login"
}
