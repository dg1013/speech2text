# Creates (or with -Remove deletes) the Desktop shortcut "s2t record", whose shortcut key runs s2t-toggle.ps1.
# Windows honours shortcut keys on Desktop and Start-menu shortcuts in every app. Run it through
# scripts/install_hotkey.sh, which fills in the WSL paths.
param([string]$Distro, [string]$Repo, [string]$Python, [string]$Keys = 'CTRL+ALT+F9', [int]$Port = 8765, [switch]$Remove)
$ErrorActionPreference = 'Stop'

# Not %LOCALAPPDATA%: run from a packaged app (a desktop app's WSL session, say), Windows redirects writes
# there into that app's own folder, where Explorer, which runs the shortcut, can't see them.
$dir = Join-Path $env:USERPROFILE '.s2t'
$toggle = Join-Path $dir 's2t-toggle.ps1'
$lnk = Join-Path ([Environment]::GetFolderPath('Desktop')) 's2t record.lnk'

if ($Remove) {
    Remove-Item -Force -ErrorAction SilentlyContinue -LiteralPath $lnk, $toggle, (Join-Path $dir 'toggle.log')
    "removed $lnk"
    return
}
New-Item -ItemType Directory -Force -Path $dir | Out-Null
Copy-Item -Force -LiteralPath (Join-Path $PSScriptRoot 's2t-toggle.ps1') -Destination $toggle
$s = (New-Object -ComObject WScript.Shell).CreateShortcut($lnk)
$s.TargetPath = (Get-Command powershell.exe).Source
$s.Arguments = "-NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File `"$toggle`" " +
               "-Distro `"$Distro`" -Repo `"$Repo`" -Python `"$Python`" -Port $Port"
$s.Hotkey = $Keys
$s.WindowStyle = 7  # minimized: no window flashing up
$s.Description = 'Start or stop recording notes (s2t scribe)'
$s.Save()
"created $lnk ($Keys) -> $toggle"
