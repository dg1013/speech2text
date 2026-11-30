# Creates (or with -Remove deletes) the Desktop shortcut "s2t notes", which runs s2t-notes.ps1: your notes in the
# browser. A shortcut key is optional (-Keys CTRL+ALT+F10). Run it through scripts/install_notes.sh, which fills in
# the WSL paths.
param([string]$Distro, [string]$Repo, [string]$Python, [string]$Keys = '', [switch]$Remove)
$ErrorActionPreference = 'Stop'

# Not %LOCALAPPDATA%: run from a packaged app (a desktop app's WSL session, say), Windows redirects writes
# there into that app's own folder, where Explorer, which runs the shortcut, can't see them.
$dir = Join-Path $env:USERPROFILE '.s2t'
$script = Join-Path $dir 's2t-notes.ps1'
$lnk = Join-Path ([Environment]::GetFolderPath('Desktop')) 's2t notes.lnk'

if ($Remove) {
    Remove-Item -Force -ErrorAction SilentlyContinue -LiteralPath $lnk, $script, (Join-Path $dir 'notes.log')
    "removed $lnk"
    return
}
New-Item -ItemType Directory -Force -Path $dir | Out-Null
Copy-Item -Force -LiteralPath (Join-Path $PSScriptRoot 's2t-notes.ps1') -Destination $script
$s = (New-Object -ComObject WScript.Shell).CreateShortcut($lnk)
$s.TargetPath = (Get-Command powershell.exe).Source
$s.Arguments = "-NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File `"$script`" " +
               "-Distro `"$Distro`" -Repo `"$Repo`" -Python `"$Python`""
if ($Keys) { $s.Hotkey = $Keys }
$s.WindowStyle = 7  # minimized: no window flashing up
$s.IconLocation = "$env:SystemRoot\System32\notepad.exe,0"
$s.Description = 'Your notes in the browser (s2t notes page)'
$s.Save()
"created $lnk$(if ($Keys) { " ($Keys)" }) -> $script"
