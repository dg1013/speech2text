"""The Windows clipboard and the focused window, through one long-lived powershell.exe (WSL interop, nothing to
install).

copy(text) puts text on the clipboard as an ordinary copy, so it shows in Win+V history; clipboard() reads the text on
it, and history() opens Win+V history itself. open(path) opens a file or folder (a note of the notebook) on the Windows
side with the program Windows has for it, or Notepad; browse(url) opens a web address in the default browser.
pages(text) finds the browser windows whose titles have the text, and with tabs=True the browser tabs too (through UI
Automation); show(page) brings one to the front, its tab chosen, as far as Windows lets a program in the background do
that. rect(title) finds a window by its title (the scribe's own is TITLE) and its screen's work area, in pixels, so
another window can be put beside it. list() names every open window and front(window) brings one forward (the window a
command names: find_window). type(text) types into the focused window: short plain text as keystrokes (SendKeys),
anything long or beyond ASCII by pasting, which borrows the clipboard for a moment, keeps the pasted text out of
clipboard history, and puts back what the clipboard held before, in every format it held (text, formatting, an image,
copied files), unless something else was copied in the meantime, which then stays. Windows running as administrator
can't be typed into. With S2T_TYPE_ONLY_INTO set, nothing is typed unless the focused window's title contains that text
(for trying it out without typing into the wrong window).
"""
import asyncio
import base64
import os
import re

KEYS_MAX = 200  # characters typed as keystrokes; longer text is pasted
SENDKEYS_SPECIAL = set("+^%~(){}[]")
TITLE = "s2t scribe"  # the scribe's terminal window title (s2t/scribe.py sets it), by which rect() finds the window
BROWSERS = {"firefox": "Firefox", "chrome": "Chrome", "msedge": "Edge", "brave": "Brave", "vivaldi": "Vivaldi",
            "opera": "Opera", "librewolf": "LibreWolf", "waterfox": "Waterfox"}  # process name -> the browser's name
# what a program is called when spoken ("type hello into Notepad"), letters only -> the process names it runs as
APPS = {
    "notepad": ("notepad",), "notepadplusplus": ("notepad++",), "word": ("winword",), "excel": ("excel",),
    "powerpoint": ("powerpnt",), "outlook": ("outlook",), "onenote": ("onenote",), "teams": ("ms-teams", "teams"),
    "chrome": ("chrome",), "googlechrome": ("chrome",), "firefox": ("firefox",), "edge": ("msedge",), "brave": ("brave",),
    "browser": tuple(BROWSERS), "webbrowser": tuple(BROWSERS), "terminal": ("windowsterminal",),
    "windowsterminal": ("windowsterminal",), "code": ("code",), "vscode": ("code",), "visualstudiocode": ("code",),
    "explorer": ("explorer",), "fileexplorer": ("explorer",), "slack": ("slack",), "discord": ("discord",),
    "zoom": ("zoom",), "obsidian": ("obsidian",), "vim": ("gvim", "vim"),
}
# words that mean the focused window, not one by name: "type hello into the window"
WINDOW_STAND_INS = re.compile(r"(?:(?:the|this|that|my|its|same)\s+)*(?:window|focused window|current window|active "
                              r"window|it|this|that|here|the same|same)?", re.I)
WINDOW_NOISE = {"the", "a", "an", "my", "this", "that", "window", "app", "application", "program", "in", "into", "of",
                "document", "doc", "file", "spreadsheet", "sheet", "page", "tab"}  # said of a window, not of its title


def _letters(text):
    return re.sub(r"[^a-z0-9]+", "", text.lower())


def find_window(spoken, windows):
    """The open window the spoken words name, from a list() of them (front to back): by the program's spoken name
    (APPS: "Notepad", "Word", "the browser"), else by the words of its title, every word said (but the, my, window,
    document and such) having to be in it: "the budget spreadsheet" finds "budget.xlsx - Excel", but "the code review
    channel" doesn't find Visual Studio Code, one word of a title being no name. Among those the one nearest the front
    wins. None when none fits, or the words only stand for the focused window (WINDOW_STAND_INS)."""
    said = spoken.strip(" ,.;:!?")
    if not said or WINDOW_STAND_INS.fullmatch(said):
        return None
    parts = [w for w in re.findall(r"[a-z0-9]+", re.sub(r"'s\b", "", said.lower())) if w not in WINDOW_NOISE]
    if not parts:
        return None
    procs = APPS.get("".join(parts))
    if procs:
        hits = [w for w in windows if w["process"].lower() in procs]
        return min(hits, key=lambda w: w["rank"], default=None)
    named = []
    for w in windows:
        words = set(re.findall(r"[a-z0-9]+", w["title"].lower())) | {w["process"].lower()}
        if all(p in words for p in parts):
            named.append(w)
    return min(named, key=lambda w: w["rank"], default=None)

POWERSHELL = r'''
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Windows.Forms
Add-Type @"
using System; using System.Collections.Generic; using System.Runtime.InteropServices; using System.Text;
public static class S2tWindow {
  [DllImport("user32.dll")] static extern IntPtr GetForegroundWindow();
  [DllImport("user32.dll", CharSet=CharSet.Unicode)] static extern int GetWindowText(IntPtr h, StringBuilder s, int n);
  public static string Title() { var s = new StringBuilder(512); GetWindowText(GetForegroundWindow(), s, 512); return s.ToString(); }
  [DllImport("user32.dll")] static extern void keybd_event(byte vk, byte scan, uint flags, UIntPtr extra);
  [DllImport("user32.dll")] public static extern uint GetClipboardSequenceNumber();  // changes whenever the clipboard does
  public static void History() {  // Win+V
    keybd_event(0x5B, 0, 0, UIntPtr.Zero); keybd_event(0x56, 0, 0, UIntPtr.Zero);
    keybd_event(0x56, 0, 2, UIntPtr.Zero); keybd_event(0x5B, 0, 2, UIntPtr.Zero);
  }
  [StructLayout(LayoutKind.Sequential)] public struct RECT { public int Left, Top, Right, Bottom; }
  [DllImport("user32.dll")] public static extern bool GetWindowRect(IntPtr h, out RECT r);
  [DllImport("user32.dll")] public static extern bool SetProcessDPIAware();
  delegate bool EnumProc(IntPtr h, IntPtr l);
  [DllImport("user32.dll")] static extern bool EnumWindows(EnumProc f, IntPtr l);
  [DllImport("user32.dll")] static extern bool IsWindowVisible(IntPtr h);
  [DllImport("user32.dll")] static extern uint GetWindowThreadProcessId(IntPtr h, out uint pid);
  public static List<string> Windows(string part) {  // "handle<TAB>process id<TAB>title" of each visible window whose title has the text, front to back
    var found = new List<string>();
    EnumWindows((h, l) => {
      var s = new StringBuilder(512);
      if (IsWindowVisible(h) && GetWindowText(h, s, 512) > 0 && s.ToString().Contains(part)) {
        uint pid; GetWindowThreadProcessId(h, out pid); found.Add(h.ToInt64() + "\t" + pid + "\t" + s);
      }
      return true; }, IntPtr.Zero);
    return found;
  }
  [DllImport("user32.dll")] static extern bool IsIconic(IntPtr h);
  [DllImport("user32.dll")] static extern bool ShowWindow(IntPtr h, int cmd);
  [DllImport("user32.dll")] static extern bool SetForegroundWindow(IntPtr h);
  [DllImport("user32.dll")] static extern bool BringWindowToTop(IntPtr h);
  [DllImport("user32.dll")] static extern bool AttachThreadInput(uint a, uint b, bool on);
  [DllImport("kernel32.dll")] static extern uint GetCurrentThreadId();
  [StructLayout(LayoutKind.Sequential)] struct FLASHWINFO { public uint Size; public IntPtr Window; public uint Flags, Count, Timeout; }
  [DllImport("user32.dll")] static extern bool FlashWindowEx(ref FLASHWINFO f);
  public static bool Front(IntPtr h) {  // restored and brought to the front the ways AutoHotkey tries; false if Windows kept it back
    if (IsIconic(h)) ShowWindow(h, 9);  // SW_RESTORE
    if (GetForegroundWindow() == h || SetForegroundWindow(h) && GetForegroundWindow() == h) return true;
    uint pid;
    uint fore = GetWindowThreadProcessId(GetForegroundWindow(), out pid), me = GetCurrentThreadId();
    if (fore != me && AttachThreadInput(me, fore, true)) {  // sharing the foreground window's input, and its right to hand over
      BringWindowToTop(h); SetForegroundWindow(h);
      AttachThreadInput(me, fore, false);
    }
    if (GetForegroundWindow() != h) {  // Alt pressed and let go twice (twice, so no menu is left open), then again
      for (uint i = 0; i < 4; i++) keybd_event(0x12, 0, i % 2 * 2, UIntPtr.Zero);
      SetForegroundWindow(h);
    }
    System.Threading.Thread.Sleep(100);
    if (GetForegroundWindow() == h) return true;
    var f = new FLASHWINFO { Window = h, Flags = 15 };  // FLASHW_ALL | FLASHW_TIMERNOFG: until it is brought forward
    f.Size = (uint)Marshal.SizeOf(f);
    FlashWindowEx(ref f);
    return false;
  }
}
"@
[S2tWindow]::SetProcessDPIAware() | Out-Null  # window positions in real pixels, as Windows Terminal takes them
$Browsers = @(BROWSER_PROCESSES)  # BROWSERS' process names, put in below
$Tabs = @{}  # tab id -> its UI Automation element, from the last 'pages', for 'show'
function NameOf($names, $id) {  # a process's name, by its id, remembered in $names
  $key = [string]$id
  if (-not $names.ContainsKey($key)) {
    $p = Get-Process -Id $id -ErrorAction SilentlyContinue
    $names[$key] = if ($p) { $p.ProcessName } else { '' }
  }
  $names[$key]
}
function TabItems($walker, $el, [int]$depth, $found) {  # the tab strip lies near the top: web pages (Document) aren't read
  $c = $walker.GetFirstChild($el)
  while ($null -ne $c) {
    $type = $c.Current.ControlType
    if ($type -eq [System.Windows.Automation.ControlType]::TabItem) { [void]$found.Add($c) }
    elseif ($depth -lt 10 -and $type -ne [System.Windows.Automation.ControlType]::Document) { TabItems $walker $c ($depth + 1) $found }
    $c = $walker.GetNextSibling($c)
  }
}
# Pages are "handle<TAB>tab id<TAB>process<TAB>rank<TAB>active<TAB>title" lines: rank is the window's place front to
# back among all windows (0 in front), active 1 for the tab its window shows (a window's own line is that tab).
function BrowserWindows([string]$part) {  # the browser windows whose titles have the text, front to back
  $names = @{}
  $rank = 0
  foreach ($w in [S2tWindow]::Windows('')) {
    $h, $id, $title = $w.Split("`t", 3)
    if ($title.Contains($part) -and $Browsers -contains (NameOf $names $id)) { "$h`t`t$($names[$id])`t$rank`t1`t$title" }
    $rank++
  }
}
function Pages([string]$part, [bool]$withTabs) {  # those windows, then with $withTabs the browsers' tabs with the text
  BrowserWindows $part
  if (-not $withTabs) { return }
  Add-Type -AssemblyName UIAutomationClient, UIAutomationTypes
  $ranks = @{}
  foreach ($w in [S2tWindow]::Windows('')) { $ranks[$w.Split("`t")[0]] = $ranks.Count }
  $names = @{}
  $script:Tabs = @{}
  $walker = [System.Windows.Automation.TreeWalker]::ControlViewWalker
  $all = [System.Windows.Automation.AutomationElement]::RootElement.FindAll(
    [System.Windows.Automation.TreeScope]::Children, [System.Windows.Automation.Condition]::TrueCondition)
  foreach ($w in $all) {
    try {
      $name = NameOf $names $w.Current.ProcessId
      if ($Browsers -notcontains $name) { continue }
      $h = [string]$w.Current.NativeWindowHandle
      $rank = if ($ranks.ContainsKey($h)) { $ranks[$h] } else { 100000 }
      $found = New-Object System.Collections.ArrayList
      TabItems $walker $w 0 $found
      foreach ($tab in $found) {
        $title = $tab.Current.Name
        if ($title -and $title.Contains($part)) {
          $active = 0
          try { if ($tab.GetCurrentPattern([System.Windows.Automation.SelectionItemPattern]::Pattern).Current.IsSelected) { $active = 1 } } catch { }
          $id = $script:Tabs.Count
          $script:Tabs[$id] = $tab
          "$h`t$id`t$name`t$rank`t$active`t$title"
        }
      }
    } catch { }  # a window that closed meanwhile
  }
}
function Zero { New-Object System.IO.MemoryStream(,[byte[]](0,0,0,0)) }
function SetQuietly([string]$t) {  # out of Win+V history and the cloud clipboard
  $d = New-Object System.Windows.Forms.DataObject
  $d.SetText($t)
  Quiet $d
  [System.Windows.Forms.Clipboard]::SetDataObject($d, $true, 10, 100)
}
function Quiet($d) {  # keeps the data object out of Win+V history and the cloud clipboard
  $d.SetData('CanIncludeInClipboardHistory', (Zero))
  $d.SetData('CanUploadToCloudClipboard', (Zero))
  $d.SetData('ExcludeClipboardContentFromMonitorProcessing', (Zero))
}
function SaveClipboard {  # every format the clipboard holds, as it holds it; $null when it holds nothing
  $d = [System.Windows.Forms.Clipboard]::GetDataObject()
  if ($null -eq $d) { return $null }
  $saved = New-Object System.Windows.Forms.DataObject
  $any = $false
  foreach ($f in $d.GetFormats($false)) {
    if ($f -in 'CanIncludeInClipboardHistory', 'CanUploadToCloudClipboard', 'ExcludeClipboardContentFromMonitorProcessing') { continue }
    try { $v = $d.GetData($f, $false); if ($null -ne $v) { $saved.SetData($f, $false, $v); $any = $true } } catch { }  # a format that can't be read back
  }
  if ($any) { $saved } else { $null }
}
function Encode([string]$t) { [Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes($t)) }
# Requests are "id op base64-argument" lines, and each reply "id ok|err base64-payload": a reply that comes after its
# request was given up on (s2t/sinks/windows.py) can't be taken for the answer to the next one.
while ($null -ne ($line = [Console]::In.ReadLine())) {
  $id, $op, $arg = $line.Split(' ', 3)
  try {
    $text = if ($arg) { [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String($arg)) } else { '' }
    $out = ''
    switch ($op) {
      'title' { $out = [S2tWindow]::Title() }
      'copy'  { [System.Windows.Forms.Clipboard]::SetDataObject($text, $true, 10, 100) }
      'get'   { if ([System.Windows.Forms.Clipboard]::ContainsText()) { $out = [System.Windows.Forms.Clipboard]::GetText() } }
      'history' { [S2tWindow]::History() }
      'rect' {  # "left top right bottom" of the first window whose title has the text, then its screen's work area
        $p = Get-Process | Where-Object { $_.MainWindowHandle -ne 0 -and $_.MainWindowTitle -like "*$text*" } | Select-Object -First 1
        if ($p) {
          $r = New-Object 'S2tWindow+RECT'
          [S2tWindow]::GetWindowRect($p.MainWindowHandle, [ref]$r) | Out-Null
          $w = [System.Windows.Forms.Screen]::FromHandle($p.MainWindowHandle).WorkingArea
          $out = "$($r.Left) $($r.Top) $($r.Right) $($r.Bottom) $($w.Left) $($w.Top) $($w.Right) $($w.Bottom)"
        }
      }
      'pickfile' {
        $d = New-Object System.Windows.Forms.OpenFileDialog
        $d.Title = 's2t: choose the file for the next command'
        $d.Filter = 'Documents (*.txt;*.md;*.csv;*.rtf;*.docx;*.pdf)|*.txt;*.md;*.csv;*.rtf;*.docx;*.pdf|All files (*.*)|*.*'
        if ($text) { $d.InitialDirectory = $text }
        if ($d.ShowDialog((New-Object System.Windows.Forms.Form -Property @{TopMost = $true})) -eq 'OK') { $out = $d.FileName }
      }
      'open'  { try { Start-Process -FilePath $text } catch { Start-Process notepad.exe -ArgumentList ('"' + $text + '"') } }
      'browse' {  # a web address, in the default browser; or "program<TAB>arguments" to open it with
        $program, $arguments = $text.Split("`t", 2)
        if ($arguments) { Start-Process -FilePath $program -ArgumentList $arguments } else { Start-Process -FilePath $program }
      }
      'windows' { $out = (Pages $text $false) -join "`n" }  # the text '': every browser window
      'pages' { $out = (Pages $text $true) -join "`n" }
      'list' {  # "handle<TAB>process<TAB>title" of every visible window with a title, front to back
        $names = @{}
        $lines = @()
        foreach ($w in [S2tWindow]::Windows('')) { $h, $id, $title = $w.Split("`t", 3); $lines += "$h`t$(NameOf $names $id)`t$title" }
        $out = $lines -join "`n"
      }
      'show' {  # "handle<TAB>tab id" from 'pages': the tab chosen, then its window brought forward; "front" if it got there
        $h, $t = $text.Split("`t")
        if ($t) { $Tabs[[int]$t].GetCurrentPattern([System.Windows.Automation.SelectionItemPattern]::Pattern).Select() }
        $out = if ([S2tWindow]::Front([IntPtr][long]$h)) { 'front' } else { 'behind' }
      }
      'beep'  { $f, $ms = $text.Split(' '); [console]::Beep([int]$f, [int]$ms) }
      'keys'  { [System.Windows.Forms.SendKeys]::SendWait($text) }
      'paste' {  # the clipboard lent for a moment; given back only if what it holds is still the text pasted
        $saved = SaveClipboard
        SetQuietly $text
        $lent = [S2tWindow]::GetClipboardSequenceNumber()
        [System.Windows.Forms.SendKeys]::SendWait('^v')
        Start-Sleep -Milliseconds 400
        if ([S2tWindow]::GetClipboardSequenceNumber() -eq $lent) {  # nothing was copied meanwhile
          if ($null -ne $saved) { Quiet $saved; [System.Windows.Forms.Clipboard]::SetDataObject($saved, $true, 10, 100) }
          else { [System.Windows.Forms.Clipboard]::Clear() }
        }
      }
    }
    [Console]::Out.WriteLine("$id ok " + (Encode $out))
  } catch { [Console]::Out.WriteLine("$id err " + (Encode $_.Exception.Message)) }
}
'''.replace("BROWSER_PROCESSES", ", ".join(f"'{name}'" for name in BROWSERS))


def sendkeys(text):
    """Text as SendKeys input: its special characters in braces, line breaks as Enter."""
    out = []
    for ch in text:
        if ch in SENDKEYS_SPECIAL:
            out.append("{" + ch + "}")
        elif ch == "\n":
            out.append("{ENTER}")
        elif ch == "\t":
            out.append("{TAB}")
        elif ch != "\r":
            out.append(ch)
    return "".join(out)


def as_keystrokes(text):
    return len(text) <= KEYS_MAX and all(32 <= ord(ch) < 127 or ch in "\n\t" for ch in text)


class NoWindows:
    """Stands in for Windows while the scribe's audio is a file (s2t/dispatch.py): the helper is never started, and
    whatever is asked of it (typing, the clipboard, a window opened or listed, a beep) is refused with the reason.
    close() has nothing to close."""

    def __init__(self, why):
        self.why, self.only_into = why, ""

    def __getattr__(self, name):
        if name.startswith("_"):
            raise AttributeError(name)

        async def refused(*args, **kwargs):
            raise RuntimeError(f"{self.why}, so Windows is left alone ({name} was asked for)")
        return refused

    async def close(self):
        pass


class Windows:
    def __init__(self, only_into=None):
        self.only_into = only_into if only_into is not None else os.environ.get("S2T_TYPE_ONLY_INTO", "")
        self._proc = None
        self._lock = asyncio.Lock()
        self._sent = 0  # requests sent, which number them: each reply names the request it answers

    async def _start(self):
        script = base64.b64encode(POWERSHELL.encode("utf-16-le")).decode()
        return await asyncio.create_subprocess_exec(
            "powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
            "-EncodedCommand", script, stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL)

    async def _call(self, op, text="", timeout=30):
        """The helper's answer to one request. A request given up on (it timed out, or its caller was cancelled) ends
        the helper, whose answer would otherwise still come, and the next request starts a fresh one; a reply that
        names another request is passed over all the same."""
        async with self._lock:
            if self._proc is None or self._proc.returncode is not None:
                self._proc = await self._start()
            self._sent += 1
            request = str(self._sent)
            try:
                self._proc.stdin.write(f"{request} {op} {base64.b64encode(text.encode()).decode()}\n".encode())
                await self._proc.stdin.drain()
                status, payload = await asyncio.wait_for(self._reply(request), timeout)
            except BaseException:  # a timeout, a cancellation, the helper gone: it can't be trusted to be in step
                self._end()
                raise
        payload = base64.b64decode(payload).decode() if payload else ""
        if status != "ok":
            raise RuntimeError(payload or "powershell.exe stopped")
        return payload

    async def _reply(self, request):
        """(status, payload) of the reply to this request; replies to requests given up on are passed over."""
        while True:
            line = await self._proc.stdout.readline()
            if not line:
                return "err", ""  # the helper ended
            answers, status, payload = (line.decode().strip().split(" ", 2) + ["", ""])[:3]
            if answers == request:
                return status, payload

    def _end(self):
        """End the helper at once; the next request starts another."""
        proc, self._proc = self._proc, None
        if proc is not None and proc.returncode is None:
            try:
                proc.kill()
            except ProcessLookupError:
                pass

    async def title(self):
        return await self._call("title")

    async def warm(self):
        """Start powershell.exe now, so the first beep or copy doesn't wait a second for it."""
        try:
            await self._call("title")
        except Exception:
            pass

    async def copy(self, text):
        await self._call("copy", text)

    async def clipboard(self):
        """The clipboard's text, "" when it holds none."""
        return await self._call("get")

    async def history(self):
        await self._call("history")

    async def rect(self, title):
        """((left, top, right, bottom) of the first window whose title has the text, (left, top, right, bottom) of
        its screen's work area), in pixels; None without such a window."""
        out = await self._call("rect", title)
        if not out:
            return None
        n = [int(v) for v in out.split()]
        return tuple(n[:4]), tuple(n[4:8])

    async def pick_file(self, start_in=""):
        """The Windows Open File dialog; the chosen file's Windows path, or "" if cancelled. It may open behind other
        windows (Windows keeps focus from programs that didn't have it), so the caller says where to look."""
        return await self._call("pickfile", start_in, timeout=600)

    async def open(self, path):
        """Open a file or folder on the Windows side, from its WSL path: with the program Windows has for it (a
        folder: Explorer), or, for a file it has none for, Notepad."""
        proc = await asyncio.create_subprocess_exec("wslpath", "-w", path, stdout=asyncio.subprocess.PIPE,
                                                    stderr=asyncio.subprocess.PIPE)
        out, err = await proc.communicate()
        if proc.returncode:
            raise RuntimeError(err.decode(errors="replace").strip() or f"wslpath couldn't translate {path}")
        await self._call("open", out.decode().strip())

    async def browse(self, url, program=None):
        """Open a web address in the default browser, or with `program`: the program and its arguments as a list,
        {url} standing for the address (Chrome with --app={url} gives the page a window of its own)."""
        if not program:
            await self._call("browse", url)
            return
        exe, *args = [str(a).replace("{url}", url) for a in program]
        await self._call("browse", exe + "\t" + " ".join(f'"{a}"' if " " in a else a for a in args))

    async def pages(self, part, tabs=False):
        """The browser windows whose titles have the text, front to back (the last used first), and with tabs=True
        the browsers' tabs whose titles have it too, through UI Automation (a second or two; the web pages themselves
        aren't read). Each a dict: handle (of its window), tab (an id for show(); None for a window), process
        ("firefox"), rank (its window's place front to back among all windows, 0 in front), active (whether its
        window shows it: always so for a window) and title."""
        found = []
        for line in (await self._call("pages" if tabs else "windows", part, timeout=60)).splitlines():
            handle, tab, process, rank, active, title = line.split("\t", 5)
            found.append({"handle": int(handle), "tab": int(tab) if tab else None, "process": process,
                          "rank": int(rank), "active": active == "1", "title": title})
        return found

    async def browser_windows(self):
        """Every browser window, front to back, as pages() gives them: the first is the one used last."""
        return await self.pages("")

    async def list(self):
        """Every visible window with a title, front to back: dicts of handle, process ("notepad"), title and rank (0
        in front), for find_window and the window slot (s2t/slots.py)."""
        found = []
        for rank, line in enumerate((await self._call("list")).splitlines()):
            handle, process, title = line.split("\t", 2)
            found.append({"handle": int(handle), "process": process, "title": title, "rank": rank})
        return found

    async def front(self, window):
        """Bring a window from list() to the front, restored if minimized. False when Windows kept it back; its
        taskbar button flashes then."""
        return await self._call("show", f"{window['handle']}\t") == "front"

    async def show(self, page):
        """Bring a page from pages() to the front: its tab chosen, its window restored. False when Windows kept it
        back (it doesn't let a program in the background take the focus); its taskbar button flashes then."""
        tab = "" if page["tab"] is None else str(page["tab"])
        return await self._call("show", f"{page['handle']}\t{tab}") == "front"

    async def beep(self, freq=880, ms=150):
        await self._call("beep", f"{freq} {ms}")

    async def type(self, text):
        if self.only_into:
            title = await self.title()
            if self.only_into not in title:
                raise RuntimeError(f"the focused window is {title!r}, not {self.only_into!r}, so nothing was typed")
        if as_keystrokes(text):
            await self._call("keys", sendkeys(text))
        else:
            await self._call("paste", text)

    async def close(self):
        if self._proc and self._proc.returncode is None:
            self._proc.stdin.close()
            try:
                await asyncio.wait_for(self._proc.wait(), 5)
            except asyncio.TimeoutError:
                self._proc.kill()
