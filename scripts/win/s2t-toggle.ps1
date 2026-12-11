# The scribe's hotkey (Ctrl+Alt+F9, set up by scripts/install_hotkey.sh, which copies this file to
# %USERPROFILE%\.s2t). It starts or stops recording in the running scribe through its control API on 127.0.0.1;
# if no scribe answers, it starts one in a terminal window, recording, which starts the live server too if none is
# running and stops it again when it quits (--start-server). Two rising beeps mean a scribe is starting; the
# scribe itself beeps high once the microphone is live (speak after that) and low when recording stops. A long
# low beep means this script failed. It runs hidden, so each press is logged in toggle.log next to it.
# The API takes a change only with the header X-S2T: 1 (s2t/guard.py), which web pages can't send; after updating
# the repo, run scripts/install_hotkey.sh again so the copy in %USERPROFILE%\.s2t sends it too.
param([string]$Distro, [string]$Repo, [string]$Python, [int]$Port = 8765)

$log = Join-Path $PSScriptRoot 'toggle.log'
function Log($what) { "$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss')  $what" | Add-Content -LiteralPath $log }

try {
    $status = Invoke-RestMethod -Method Post -Uri "http://127.0.0.1:$Port/toggle" -Headers @{ 'X-S2T' = '1' } -TimeoutSec 3
    Log "the scribe on port $Port is now $(if ($status.recording) { 'recording' } else { 'stopped' })"  # it beeps
} catch {
    if ($null -ne $_.Exception.Response) {  # a server answered, and refused: don't start a second scribe
        Log "the server on port $Port refused the toggle ($($_.Exception.Message)); nothing started"
        [console]::Beep(220, 500)
        exit 1
    }
    Log "no scribe answered on port $Port ($($_.Exception.Message)); starting one"
    try {
        $command = "'$Python' -m s2t.scribe --start-server --api-port $Port || read -p 'The scribe stopped. Press Enter to close.'"
        Start-Process -ErrorAction Stop -FilePath 'wsl.exe' -ArgumentList "-d $Distro --cd `"$Repo`" -- bash -lc `"$command`""
        [console]::Beep(660, 120); [console]::Beep(880, 120)
    } catch {
        Log "couldn't start one: $($_.Exception.Message)"
        [console]::Beep(220, 500)
    }
}
