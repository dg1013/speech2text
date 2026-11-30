# The Desktop shortcut "s2t notes" (set up by scripts/install_notes.sh, which copies this file to %USERPROFILE%\.s2t).
# It opens your notes in the browser through WSL (python -m s2t.notes_app): the notes page comes forward if it is open
# already; if its server isn't running, the hidden process started here serves it until it stops by itself, after
# half an hour unused. Its output goes to ~/.cache/s2t/notes_app.log in WSL. It runs hidden, so each launch is logged
# in notes.log next to it; a long low beep means it failed.
param([string]$Distro, [string]$Repo, [string]$Python)

$log = Join-Path $PSScriptRoot 'notes.log'
function Log($what) { "$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss')  $what" | Add-Content -LiteralPath $log }

try {
    $command = "mkdir -p ~/.cache/s2t && exec '$Python' -m s2t.notes_app >> ~/.cache/s2t/notes_app.log 2>&1"
    Start-Process -ErrorAction Stop -WindowStyle Hidden -FilePath 'wsl.exe' `
        -ArgumentList "-d $Distro --cd `"$Repo`" -- bash -c `"$command`""
    Log 'opening the notes page'
} catch {
    Log "couldn't start it: $($_.Exception.Message)"
    [console]::Beep(220, 500)
}
