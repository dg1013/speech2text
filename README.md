# speech2text

A voice interface that runs on your own computer. You talk; a Whisper server on the same machine turns the speech
into text as you go, and a program called the scribe keeps it as a timestamped note. Say "computer" and a command,
and the scribe acts on it instead: a line in a named note or today's journal, words typed into a Windows program, a
file chosen. Nothing leaves the computer: the servers listen on 127.0.0.1, and the models run offline once
downloaded.

It is for anyone who works on Windows with WSL2 and wants notes and spoken commands without sending their voice to a
service. Two things said to it, and what each left behind:

| You say | You get |
|---|---|
| "Here is the plan for today. Finish the slides and send them to the team by Friday." | a paragraph in the recording's note, with its time: `**00:00:00** Here is the plan for today. Finish the slides and send them to the team by Friday.` |
| "Computer, add eggs and coffee to the shopping list." | a line in the note "Shopping list": `- 23:04 Eggs and coffee` |

After the [setup](#quickstart), one command plays those two sentences through all of it, with no microphone.

| If you have | Start with |
|---|---|
| one minute | [At a glance](#at-a-glance) and [What it does, in one recording](#what-it-does-in-one-recording) |
| five minutes | [How it works](#how-it-works), with the reason behind each part, and [How well it works](#how-well-it-works) |
| a computer to try it on | [Quickstart](#quickstart): one command plays a recorded clip through all of it, with no microphone and no GPU needed |
| code to read or change | [The parts](#the-parts) and [Working on the code](#working-on-the-code) |

A line that starts with ▸ opens when clicked: the page is short as it stands, and the detail is one click down.

## At a glance

- **What it is.** Live captions, timestamped notes and spoken commands for a desktop computer: about 9,600 lines of
  Python, and 6,600 more of tests.
- **How a command is read.** Fixed rules first (regular expressions), then sentence embeddings for wordings the
  rules miss, then a check of the reading against what exists, such as a note by that name. A reading the scribe is
  unsure of asks "Did you mean ...?" before anything runs.
- **How it stays local.** The servers answer only on 127.0.0.1 and refuse requests from web pages, the models load
  from disk, and a script runs all of it inside a network that has nothing but loopback, then again under `strace`
  to list every address it touches.
- **Who may give orders.** Only the person at the microphone. Audio played from a file is shown and not obeyed, a
  clip that comes with the repo is played only if it is the file that was reviewed, and a web page can't reach the
  servers.
- **What is measured.** 89 of 89 regression commands are read right, and none of 21 lines of ordinary speech runs a
  command. The matcher by meaning finds 92% of the phrases it was tuned on and 62% of a held-out set; both numbers
  are [below](#how-well-it-works), with what they mean.
- **How it is tested.** About 480 unit tests that need no GPU, microphone or Windows and run in about a minute. CI
  runs them and the evaluations on every push.
- **Built with.** Python 3.12 and asyncio, WebSockets, FastAPI, PyTorch and Whisper (through WhisperLiveKit),
  sentence-transformers, sherpa-onnx, FFmpeg, PowerShell for the Windows side, plain JavaScript for the notes page,
  GitHub Actions.

## What it does, in one recording

`scripts/demo.sh` plays [`server/demo.wav`](server/demo.wav) to the scribe as if it were the microphone: a sentence
of dictation, a pause, then "Computer, add eggs and coffee to the shopping list.", spoken by a synthetic voice.
This is its output, from a fresh checkout on a GPU (one path shortened):

```text
demo: starting the live server's turbo preset on 127.0.0.1:8001 (its log: notes/demo/live-server.log)
demo: the live server is up after 11s
demo: demo.wav played as the microphone; everything written goes into notes/demo/
-- the audio is a file, which gives no orders: only its notebook commands run, writing into notes/demo/notebook
-- recording to notes/demo/recordings/2026-12-10/230404
-- wake-word spotter ready: "computer" is heard in the audio too
-- commands by meaning ready: 238 examples for 19 intents
[00:00:00] Here is the plan for today. Finish the slides and send them to the team by Friday.
-- added to the new note "Shopping list" (notes/demo/notebook/shopping-list.md): Eggs and coffee
-- the audio ended; finishing the last words
[00:00:07] » Computer, add eggs and coffee to the shopping list
saved notes/demo/recordings/2026-12-10/230404/: note.md (1 paragraphs), transcript.jsonl (1 segments), audio.wav (00:00:16)
```

The fourth line is the scribe saying how much a recording may do. A file is not the person at the microphone, so
what a file says after "computer" is shown and not carried out; the demo allows its clip one thing, writing notes
into the demo's own folder (number 9 under [The problems behind it](#the-problems-behind-it)).

The dictated sentence went into the recording's note, with the time it was said; the command (marked `»`) ran
during the pause after it, stayed out of the note, and wrote to the notebook instead:

```text
== notes/demo/recordings/2026-12-10/230404/note.md
# Note 2026-12-10 23:04

**00:00:00** Here is the plan for today. Finish the slides and send them to the team by Friday.

== notes/demo/recordings/2026-12-10/230404/transcript.jsonl
{"start": 0.62, "end": 4.84, "speaker": 1, "text": " Here is the plan for today. Finish the slides and send them to the team by Friday.", "language": "en"}

== notes/demo/notebook/shopping-list.md
# Shopping list

## 2026-12-10

- 23:04 Eggs and coffee
```

`audio.wav` sits beside the note. With a microphone the same happens live: the words appear in grey while Whisper
is still revising them, and turn white once final.

## How it works

The path of one spoken line:

```mermaid
flowchart TD
    you(["You speak"])
    subgraph local["On this computer only (127.0.0.1)"]
        server["Live server<br/>Whisper turns the audio into text,<br/>revising it as you go"]
        spotter["Wake-word spotter<br/>a small model that listens<br/>only for 'computer'"]
        scribe["Scribe<br/>waits until you pause and the line stops changing,<br/>then asks: does it end with 'computer' and a command?"]
        note[("The recording's note<br/>the text with its times,<br/>and the audio")]
        cmd["A command<br/>read by rules, then by meaning,<br/>checked, then carried out"]
    end
    you -- audio --> server
    you -- audio --> spotter
    server -- text --> scribe
    spotter -- "heard it" --> scribe
    scribe -- no --> note
    scribe -- yes --> cmd
```

A command is read in steps, each tried only when the one before it has no answer:

| Step | What decides | When |
|---|---|---|
| 1. Rules | regular expressions in [`actions.yaml`](actions.yaml), tried in order; the whole phrase must match | always first: exact, fast, easy to test |
| 2. Meaning | the nearest example sentence in [`intents.yaml`](intents.yaml), by sentence embedding: a near match runs, a middling one asks "Did you mean ...?" | only when no rule matches |
| 3. Check | what the command needs, against what was said and what exists: "open the note called budget" is refused when no note has that name | before any reading is acted on |

Whatever none of them takes is speech, and stays in the note.

### The problems behind it

Each part of the code answers one problem. The line says what the problem is and what was done; open it for the
details, what it costs, and where the code and its tests are.

<details>
<summary><b>1. A streamed transcript keeps changing.</b> The scribe acts on a line only once it has settled, and only once however often the line comes back.</summary>

**The problem.** Whisper, streamed, keeps revising its newest line as more audio arrives. A command that ran the
moment its words appeared would run on words that are about to change. And a line arrives more than once: as it
settles, again as it turns final, and again if the connection to the server drops and the audio is resent.

**What the code does.**

- The live server starts a new line after 1.5 s of silence, and the client calls a line **settled** once the
  speaker has been quiet for `settle` seconds (1.5, in `actions.yaml`) and the server has nothing still undecided.
  With the two set alike, a settled line won't grow any more, so the scribe can act on it a whole sentence before it
  turns final, which needs the next line to start.
- How long a command waits depends on what it takes. One with a fixed phrase ("computer, copy that") runs at the
  first settle. One that takes your words ("computer, add to the shopping list: ...") waits three times as long
  (4.5 s), since the sentence may go on, and one still missing its words four times as long (6 s). A command may run
  across pauses that way, over three lines at most.
- Enter in the scribe's terminal stands in for the pause. A line that never settled, because the audio ended first,
  acts when it turns final.
- Each recording keeps a history of what was done with its lines, each line known by when it starts: a command runs
  once per line however often the line comes back, and a line said at the same second of the next recording is a new
  line.
- When the connection drops, the client reconnects and resends the audio from shortly before speech resumed after
  the last final line, so words that weren't final yet are transcribed again instead of lost. Not from the end of
  that line: the server's end time can fall inside the last word, and Whisper turns that scrap into a word of its
  own.

**The cost.** A command runs 1.5 to 6 s after you stop speaking. That is the price of not acting on words that are
still changing.

**Where.** `LiveClient` in [`s2t/client.py`](s2t/client.py); `Dispatcher.settled`, `Dispatcher.final` and `History`
in [`s2t/dispatch.py`](s2t/dispatch.py). Tests: [`tests/test_client.py`](tests/test_client.py),
[`tests/test_recordings.py`](tests/test_recordings.py).

</details>

<details>
<summary><b>2. The recognizer sometimes loses the wake word.</b> A second, small model listens for "computer" alone. It can put the word back, but can't make a command by itself.</summary>

**The problem.** The live server sometimes loses the first word after a long pause, or writes other words for it.
For a command that first word is "computer", so the command is heard as ordinary speech and nothing happens.

**What the code does.**

- A second, much smaller model listens to the same audio for "computer" alone: sherpa-onnx's English keyword
  spotter, a 3.3M-parameter zipformer, on the CPU at about 1% of one core.
- Where it heard "computer" open a line whose words lack it, the dispatcher puts the wake word back, in front of the
  words or in place of the first one or two, but only if that makes a command. The spotter can't turn speech into a
  command: the words after the wake word still have to be one.
- A line that says nothing but "stop recording", without the wake word, is not run; the log says it was heard
  without "computer", in case the word was lost.
- On a recording's first line, a few commands that can't be mistaken for speech count without the wake word
  (`bare: true` in `actions.yaml`), since it may have been said before the microphone was live.
- Without its model, or without sherpa-onnx, the spotter is off and the scribe works without one.

**The cost.** One more model to download (about 20 MB) and one more thing listening.

**Where.** [`s2t/spotter.py`](s2t/spotter.py); `Grammar.woken` in [`s2t/commands.py`](s2t/commands.py);
`Dispatcher._woken` in [`s2t/dispatch.py`](s2t/dispatch.py). Tests:
[`tests/test_spotter.py`](tests/test_spotter.py).

</details>

<details>
<summary><b>3. Exact rules are brittle, and loose matching is risky.</b> Rules go first. Matching by meaning runs a command alone only when it is sure, and otherwise asks.</summary>

**The problem.** A regular expression knows exactly what it matches, but people don't say a command the same way
twice, and Whisper spells the same words several ways. Matching by meaning takes other wordings, but it can also take
an ordinary sentence for a command, or one command for another.

**What the code does.** It uses both, in a fixed order, and lets the looser one act alone only when it is sure.

- **One spelling first.** Before anything reads a phrase, each thing it names is put in one spelling: "the most
  recently copied item", "what I just copied" and Whisper's "flip board" all become "the clipboard". A new way of
  saying a thing is added once and both layers below get it. The words a command passes on, such as the text to
  type, are restored as they were said.
- **Rules.** A command runs from the wake word to the end of the sentence, and the phrase must match a rule's `say`
  pattern entirely; rules are tried in order. "Computer science is fun." matches none and stays speech, and so does
  "I like my computer. Copy that.", where "computer" ends one sentence and the phrase stands in the next.
- **Meaning.** A phrase no rule matches is turned into a vector by a small sentence-embedding model
  (all-MiniLM-L6-v2, on the CPU) and compared with the example sentences of every command. At a score of 0.70 or
  more, and 0.08 clear of the runner-up, the command runs. From 0.60 the scribe asks "Did you mean ...?". Below that
  it is no command. The model loads in a thread, and until it is ready the rules decide alone.
- **Learning, only when asked.** After a yes to "Did you mean ...?" the command runs, and the scribe then asks
  whether to save the words as a way to say it; after a no, "computer, I meant ..." saves them as another command.
  Saved phrases go to a file git ignores, and the evaluations leave them out.
- **Two files kept in step.** A rule with free words in it ("type *anything*") can take an example meant for another
  command, or cut its words wrong. A test tries every example against the rules and fails when a new one goes
  astray.

On the author's computer there is one more step. Words that nothing took are put to a language model running on the
same machine, which picks one of the scribe's commands or none. Its answer is held to that list by a JSON schema, so
it can't invent a command; its pick never runs without a yes to "Run ...?"; and each time it is asked, what it was
shown and what it answered are kept in a trace file.

**The cost.** The matcher by meaning is far better on phrases like those it was tuned on than on new ones: 92%
against 62%, under [How well it works](#how-well-it-works). It is a fallback, and the thresholds keep it from running
what it is unsure of.

**Where.** [`s2t/canon.py`](s2t/canon.py), [`s2t/commands.py`](s2t/commands.py),
[`s2t/intents.py`](s2t/intents.py), [`s2t/guess.py`](s2t/guess.py). Tests:
[`tests/test_commands.py`](tests/test_commands.py), [`tests/test_intents.py`](tests/test_intents.py),
[`tests/test_collisions.py`](tests/test_collisions.py), [`tests/test_guess.py`](tests/test_guess.py).

</details>

<details>
<summary><b>4. A phrase that matches is not yet a command that makes sense.</b> Each reading is checked against what was said and what exists before anything runs.</summary>

**The problem.** A rule can match words that aren't what it wants. "Computer, take notes on Monday" matches the rule
for starting a note, but "Monday" is a day, not a title.

**What the code does.** Each command lists what it needs, its *slots*, and a reading is checked against what was
said and what exists before it is acted on. Each slot comes out as one of:

| Outcome | Meaning |
|---|---|
| found | named, and it exists: a note, a file, a day |
| missing | not named |
| impossible | named, but there is no such thing, or not as the command wants it |
| new | a note named that doesn't exist yet: naming it makes it |
| unchecked | it can't be checked now, so the command looks again when it runs |

When the first reading has a defect, the phrase's other readings are tried: every other rule that matches, and the
commands it is near by meaning. One without a defect is taken, and the scribe says it read the phrase so; with
several, it asks which was meant; with none, the first reading stands, and a command that names what doesn't exist
is refused with the reason. These are what two such lines make, from `python -m s2t.commands test`:

```text
computer, take notes on Monday           -> refused: "Monday" is a day, not a title
computer, open the note called budget    -> refused: no note called "budget" (the notes: Shopping list, ...)
```

The checks use the same finders the commands use when they run, so a reading that passes can't fail later for the
same reason.

**The cost.** Each kind of slot needs a finder, and some things can't be known in time: a file made a second ago may
not be among those last seen, so a file can be found by the check but never ruled out by it.

**Where.** [`s2t/slots.py`](s2t/slots.py), with each command's slots in [`intents.yaml`](intents.yaml). Tests:
[`tests/test_slots.py`](tests/test_slots.py).

</details>

<details>
<summary><b>5. "Local only" should be something you can check.</b> A script runs everything with no network but loopback, then lists every address it touches.</summary>

**The problem.** Saying that nothing leaves the computer is easy. Libraries download models, look names up and send
usage reports without being asked.

**What the code does.**

- The servers listen on 127.0.0.1. Requests the scribe makes go to this computer only, through no proxy, and follow
  a redirect only to the same address.
- Model libraries are told to stay offline, so whatever a program loads comes from the local caches or fails. One
  script downloads the models, once, and checks Whisper's and the spotter's files against their published SHA-256.
- [`scripts/offline_check.sh`](scripts/offline_check.sh) tests the claim in two ways. It runs the smoke test inside
  a network that has nothing but loopback, so any attempt to reach another machine fails. Then it runs the same on
  the normal network under `strace` and lists every address the processes connect to, send to or bind: it passes
  when each one is this computer and no name is looked up.
- That check is how ONNX Runtime's usage reports were found: the library reported each new model session to its
  maker. They are turned off before the library is first imported, and the wake-word spotter is pinned to a version
  whose bundled runtime has no network code at all.

**The cost.** A model can't be fetched by accident, so a new one needs a deliberate download. And it covers what is in
this repo: a command you add yourself can start a program that uses the network.

**Where.** [`s2t/config.py`](s2t/config.py), [`s2t/sinks/http.py`](s2t/sinks/http.py),
[`scripts/get_models.sh`](scripts/get_models.sh), [`scripts/offline_check.sh`](scripts/offline_check.sh).

</details>

<details>
<summary><b>6. A server on 127.0.0.1 can still be reached by a web page.</b> Three checks keep pages out and let local programs in.</summary>

**The problem.** Listening on 127.0.0.1 keeps other computers out, but not a web page open in a browser on the same
computer. Such a page could try to start a recording, or read the notes.

**What the code does.** Three checks, in one small module that both servers use:

- **Host.** A request must name the server as 127.0.0.1 or localhost with its port. A page elsewhere can only reach
  it under another name that leads here (DNS rebinding), and is refused.
- **Origin.** A browser says which page a request comes from, and one from any page but the server's own is refused.
  WebSocket handshakes are checked the same way, since browsers let any page open a WebSocket to any address. A
  program that isn't a browser sends no Origin, and is let in.
- **A header for changes.** A request that changes something needs the header `X-S2T: 1`. A page elsewhere can't
  send a header of its own without asking first, and these servers never say yes.

The notes page also only reads: no request to it writes a note or starts a program. It serves nothing that a link
leads to outside the notes' folders, shows any HTML written in a note as text, and sends a policy that keeps the
page from loading anything from elsewhere.

**The cost.** The Windows hotkey and any script that changes something must send the header.

**Where.** [`s2t/guard.py`](s2t/guard.py), used by [`s2t/api.py`](s2t/api.py) and
[`s2t/notes_app.py`](s2t/notes_app.py). Tests: [`tests/test_api.py`](tests/test_api.py),
[`tests/test_notes_app.py`](tests/test_notes_app.py).

</details>

<details>
<summary><b>7. A score is only worth what its test set is.</b> Three sets with three jobs, and the held-out one is never tuned on.</summary>

**The problem.** The matcher's thresholds were tuned on a set of phrases, and its score on that same set says little
about phrases it hasn't seen.

**What the code does.** There are three sets, each with a different job, and this page gives all three numbers.

- A **regression set** of lines as Whisper writes them, each with the command it must make, and lines that must stay
  speech. It was collected while the rules were written, so it shows that nothing broke, not how well new lines are
  read.
- A **development set** for the matcher by meaning, the one its thresholds were tuned on.
- A **held-out set** written after the tuning and never used for it. A test fails if any phrase in it is one of the
  examples, or is taken by a rule.

Each check exits non-zero when it misses its target, and CI runs them. The held-out set is printed in CI but doesn't
fail the build: a result that someone has to fix would soon be tuned on, and then it would be one more development
set.

**The cost.** The honest number is the lower one, 62%.

**Where.** [`tests/commands_eval.yaml`](tests/commands_eval.yaml),
[`tests/intents_eval.yaml`](tests/intents_eval.yaml), [`tests/intents_heldout.yaml`](tests/intents_heldout.yaml),
[`tests/test_eval_cli.py`](tests/test_eval_cli.py), [`.github/workflows/checks.yml`](.github/workflows/checks.yml).

</details>

<details>
<summary><b>8. One person's tools in a public repo.</b> They are in the code, and switched off wherever their settings are missing.</summary>

**The problem.** Some of the scribe's commands drive other programs, which this repo doesn't include: a vim
assistant, a tracker, an AI-text detector. Leaving them out would hide how the harder commands work. Leaving them in
as they are would give everyone else commands that fail.

**What the code does.**

- Those tools are set up in `local.yaml`, which git ignores; [`local.example.yaml`](local.example.yaml) shows its
  layout with placeholder paths.
- Where a tool's section is missing, its rules and examples are still read, so a line is understood exactly as on the
  author's computer. But a line read as one of that tool's commands is then no command: the words stay in the note,
  nothing asks about them, and the tool is never contacted.
- The tests and the regression set read `local.example.yaml`, so they cover every command on any computer.
- Commands beyond the basic ones live in a folder outside the repo, which `local.yaml` names. Its rules and examples
  join the repo's, and its Python package can add handlers and slot types.

**The cost.** Rules and examples that most readers can't run sit beside those they can.
[Only on the author's computer](#only-on-the-authors-computer) says which are which.

**Where.** `OWN_TOOLS` and `Grammar.here` in [`s2t/commands.py`](s2t/commands.py); [`s2t/config.py`](s2t/config.py);
[`s2t/local_tools.py`](s2t/local_tools.py). Tests: [`tests/test_own_tools.py`](tests/test_own_tools.py),
[`tests/test_tracker_off.py`](tests/test_tracker_off.py).

</details>

<details>
<summary><b>9. A recording can say "computer" too.</b> Audio from a file is shown, not obeyed, and a clip is played only if it is the one that was reviewed.</summary>

**The problem.** The scribe can play a file in place of the microphone, which is how the demo and the smoke test run.
But a file is not the person at the microphone: whoever made it chose its words, and a speech model can be made to
hear words in audio that a listener doesn't. Played with the microphone's authority, a clip could type into the window
in front, replace the clipboard, teach the matcher a phrase, or say "computer, yes" to the scribe's own question. A
file that is only named like audio is a second way in: left to look at the content, FFmpeg takes a playlist called
`clip.wav` for a playlist, and plays the files it lists, which can be any other audio on the computer.

**What the code does.**

- **A file gives no orders.** With `--input`, what a file says after "computer" is read and shown as a command, and
  not carried out. A file is never asked a question, so it can't answer one. Nothing is learned from it, dictation
  stays off, and the tracker, the files and the open windows aren't looked at.
- **One thing can be allowed.** `--file-commands notebook` lets a file's commands write notes, and nothing else, into
  the folder `--notebook` names for that run. The demo uses it, so its clip can add to a shopping list in
  `notes/demo/` and do nothing more.
- **Three locks, not one.** The check sits where a command is acted on. The queue and the switches refuse a file's
  work a second time, so a command added later can't run by another way. And for a file the scribe has no Windows
  helper at all, only a stand-in that refuses.
- **A file is read as what its name says.** FFmpeg is told which reader to use by the ending of the name (`.wav`,
  `.mp3`, `.m4a`, ...) and to open that one file, so a playlist named as audio is no audio, and nothing is played.
- **A clip of the repo's is played only if it was reviewed.** [`server/SHA256SUMS`](server/SHA256SUMS) lists the
  clips' checksums. The demo, the smoke test and the live server's warm-up check a clip against it first, and check
  that it is plain audio of a minute at most, which still holds if the list were changed along with the clip.
- **The clips are built, not accepted.** [`scripts/make_clips.sh`](scripts/make_clips.sh) speaks them from the words
  written in it. Its voices never say a sentence the same way twice, so a clip built again is a new take, with a
  checksum of its own. CI fails a pull request that changes a binary file.

**The cost.** Playing one of your own recordings back no longer repeats the commands said in it. And a clip built
again has to be listened to and tested again.

**Where.** `Dispatcher._from_a_file` in [`s2t/dispatch.py`](s2t/dispatch.py); `NoWindows` in
[`s2t/sinks/windows.py`](s2t/sinks/windows.py); `READERS` in [`s2t/capture.py`](s2t/capture.py);
[`s2t/clips.py`](s2t/clips.py). Tests: [`tests/test_file_audio.py`](tests/test_file_audio.py),
[`tests/test_clips.py`](tests/test_clips.py), [`tests/test_capture.py`](tests/test_capture.py).

</details>

<details>
<summary><b>Smaller things.</b> A slow start that says how long it will take, usage counted without the words, and two more.</summary>

- **A slow start says how long it will take.** When the scribe starts the live server, it records meanwhile and
  sends what it recorded once the server is up. While the server loads, a line every few seconds gives the time so
  far and an estimate from its earlier starts ([`s2t/launch.py`](s2t/launch.py),
  [`s2t/live_server.py`](s2t/live_server.py)).
- **Usage is counted without the words.** The usage log holds times, labels and numbers: which commands ran and how
  each ended, and what was heard with the wake word but not run. It never holds what was said
  ([`s2t/usage.py`](s2t/usage.py)).
- **Typing into Windows goes through one PowerShell process** that stays open, so a command doesn't pay for starting
  one. Long text, and text that isn't plain ASCII, is pasted instead of typed key by key, and the clipboard is given
  back afterwards ([`s2t/sinks/windows.py`](s2t/sinks/windows.py)).
- **A program a command starts is one written in `actions.yaml`.** The spoken text fills in its arguments, and no
  shell is involved, so words can't become a command line ([`s2t/sinks/shell.py`](s2t/sinks/shell.py)).

</details>

<details>
<summary><b>Words used here.</b> Scribe, settled, final, slot, sink and the rest.</summary>

| Word | Meaning |
|---|---|
| live server | WhisperLiveKit running Whisper, started by `server/live.sh`, on 127.0.0.1:8001 |
| scribe | the program you run, `python -m s2t.scribe`: it records, shows the words, keeps the note and acts on commands |
| recording | one stretch from start to stop, kept in `notes/<date>/<time>/` as `audio.wav`, `transcript.jsonl` and `note.md`. The code also calls it a session |
| line | a stretch of speech between two pauses, as the live server sends it. The code also calls it a segment |
| settled | said of a line once the speaker has been quiet for 1.5 s after it and the server has nothing still undecided: it won't grow any more |
| final | said of a line once the next one has started, or the audio has ended: it won't change any more |
| wake word | "computer", which every command starts with |
| rule | one entry of `actions.yaml`: a pattern to say (`say`) and what to do (`do`) |
| intent | a command as `intents.yaml` names it, such as `notebook/add`, with example sentences for it |
| slot | something a command needs, such as a note's name, with a check for it |
| sink | what a command acts on: the notebook, the Windows clipboard, a file. Each is a module in `s2t/sinks/` |
| notebook | named notes as Markdown files in `~/notes`. The journal is the page for today |

</details>

## How well it works

Speech recognition and command routing are measured separately, and only routing is measured here: from text to
command, on lines as Whisper writes them.

| What is checked | Result |
|---|---|
| Commands read right, on a regression set of 89 lines | 89 of 89 |
| Lines of ordinary speech that run a command, of 21 | 0 |
| The matcher by meaning, on the 73 phrases its thresholds were tuned on | 67 find their command (92%) |
| The matcher by meaning, on 39 held-out phrases written after the tuning | 24 find their command (62%) |
| Ordinary sentences the matcher by meaning would run as a command, of 94 | 0; it would ask about 8 |

So the matcher by meaning generalizes much less well than its development score suggests, though it stays
conservative with ordinary speech. It is a fallback behind the rules, and what it is unsure of asks first. Each check
exits non-zero when it misses its target, and CI runs them; the held-out set is printed there without gating, since
it is only held out while nothing is tuned on it. This repo doesn't measure Whisper's accuracy: OpenAI's published
numbers for the model apply.

<details>
<summary><b>The full numbers.</b> What is in each set, every count, what the misses are, and what isn't measured.</summary>

**The three sets.** Every line in them was written for the tests, and the names are made up.

| Set | File | What is in it | What it is for |
|---|---|---|---|
| Regression | [`tests/commands_eval.yaml`](tests/commands_eval.yaml) | 89 lines that must make a given command and 21 that must stay speech, in the shapes the live server gives them: sentences broken where a speaker pauses, commas lost, fillers, a word misheard | Collected while the rules were written, so it shows that nothing broke. It says little about lines nobody has tried |
| Development | [`tests/intents_eval.yaml`](tests/intents_eval.yaml) | 73 phrases that no rule matches, each with the command it means, and 64 ordinary sentences | The matcher's thresholds were tuned on it. 4 of the phrases are word for word examples of `intents.yaml` |
| Held-out | [`tests/intents_heldout.yaml`](tests/intents_heldout.yaml) | 39 phrases and 30 ordinary sentences, written after the tuning and never used for it. Only commands that work in a fresh checkout; none is an example, and no rule takes any | The matcher on phrases it has not seen |

The regression set goes through the whole reading: the rules, then the matcher by meaning, then the check of what
each command needs, against a made-up sample of notes, open windows and tracker companies (`SAMPLE` in
[`s2t/slots.py`](s2t/slots.py)). The other two sets test the matcher by meaning alone.

**The whole reading, on the regression set.**

| | Result |
|---|---|
| Lines that must make a command | 89 of 89 right |
| Lines that must stay speech | 0 of 21 run a command |
| By the rules alone (`--no-intents`), leaving out the 4 lines that need the matcher | 85 of 85 right; 0 of 21 |

**The matcher by meaning alone.** A phrase *finds its command* when the nearest example belongs to the command it
means, whether the match is near enough to run or only near enough to ask "Did you mean ...?".

| | Development set | Held-out set |
|---|---|---|
| **Phrases that mean a command** | **73** | **39** |
| find it, near enough to run | 55 | 17 |
| find it, near enough to ask | 12 | 7 |
| **find their command, in all** | **67 (92%)** | **24 (62%)** |
| would ask about another command | 2 | 2 |
| would run another command | 2 | 1 |
| find no command, so the words stay in the note | 2 | 12 |
| **Ordinary sentences** | **64** | **30** |
| would run a command | 0 | 0 |
| would ask about one | 5 | 3 |

Of the phrases that find their command, the words passed on with it (what to type, what to add to a note) are cut
wrong in none on the development set and in 2 on the held-out set.

**What the misses are.** Most held-out misses are quiet ones. Of the 15, 12 find no command at all, so nothing
happens and the words stay in the note; 2 would ask about the wrong command; and 1 would run the wrong one, "start
typing whatever I say", which is read as turning dictation off.

The scores above are the matcher's alone. In the scribe a phrase goes through the rules first and the slot checks
after, and the six development misses, all notebook commands, end up like this:

- three are taken by the rules to the right place, today's journal;
- one is set right by the slot check: no name for a new note was said, so it opens the note named;
- one asks which command was meant;
- one runs the wrong command: "let me take some notes about the planning meeting" adds a line to a note instead of
  starting one.

The two that would run another command by meaning alone come from the words of the argument: "make a note that I
must call the plumber" lies nearest an example about adding "call the plumber" to a list.

**Keeping the held-out set held out.** A phrase from it that is added to `intents.yaml`, or a threshold moved
because of a result on it, makes it one more development set. So a test fails if any of its phrases is an example,
or is taken by a rule ([`tests/test_eval_cli.py`](tests/test_eval_cli.py)), and CI prints its result without failing
the build on it.

**What is not measured.**

- How accurately Whisper hears, on any speaker or microphone.
- The path from audio to command as a rate. The demo and the smoke test each play one clip through all of it, which
  checks that the parts fit, not how often a spoken command is heard right.
- How often the wake-word spotter hears "computer", or hears it where it wasn't said. The tests cover what the
  scribe does with what the spotter heard, not how well it hears.

**Checks of the plumbing.** These exit non-zero when they fail, like the evaluations.

- [`scripts/demo.sh`](scripts/demo.sh) plays one clip through the live server and the scribe, and exits 1 if the
  command in it wrote nothing, or if the clip isn't the file that was reviewed.
- [`scripts/smoke.sh`](scripts/smoke.sh) starts the live server on a spare port and transcribes `server/warmup.wav`
  three ways: the server's REST endpoint, its WebSocket, and the scribe. The WebSocket's and the scribe's
  transcripts must agree with the REST one's, on 60% of the words at least. It also checks that the server listens
  on 127.0.0.1 only.
- [`scripts/offline_check.sh`](scripts/offline_check.sh) runs the smoke test inside a network that has nothing but
  loopback, then again on the normal network under `strace`, and passes when every address the processes touch is
  this computer and no name is looked up.
- `python -m s2t.clips check server/*.wav` passes when each clip is the file `server/SHA256SUMS` lists and plain
  audio. The demo, the smoke test and CI run it.

**Reading the output.** Each evaluation prints a line per case, then its counts. In the matcher's output, "in the
ask band" counts every phrase that would ask, the ones that would ask about another command included: 14 on the
development set (12 and 2 in the table above) and 9 on the held-out set (7 and 2). An evaluation exits 1 when it
misses its target (90% of the phrases find their command, and no ordinary sentence runs one) and 2 when the
matcher's model can't load, so a missing model can't pass for a passing check. The held-out run exits 1, since 62%
misses that target:

```bash
.venv/bin/python -m s2t.intents eval --set heldout
```

</details>

## Quickstart

### What you need

| For | Needs |
|---|---|
| Everything | Linux or WSL2 (tested on Ubuntu 22.04 under WSL2), Python 3.12, FFmpeg |
| Captions in real time with the default `turbo` model | an NVIDIA GPU with a CUDA 13 driver (tested on an RTX 3090). Without one, the `fast` preset (Whisper small.en) runs on the CPU: it kept up with the demo clip here, but writes less punctuation, while `turbo` on the same CPU took three times the audio's length |
| The microphone | WSL2's WSLg audio (`scripts/mic_check.sh` checks it), or any PulseAudio source (`S2T_PULSE_SOURCE`) |
| Copying and typing into programs, the hotkey, the notes shortcut, beeps | Windows, with this running in WSL2 (it drives `powershell.exe`) |
| vimBot, the tracker, the AI-text detector | programs this repo doesn't include: see "Only on the author's computer" below |

### Setup, once

From a clone of this repository:

```bash
sudo apt install ffmpeg
```

```bash
python3.12 -m venv .venv
```

(Ubuntu 22.04 ships Python 3.10: `uv python install 3.12`, or the deadsnakes PPA, provides 3.12.)

PyTorch comes from its own index: the CPU-only build, or the CUDA 13 build for an NVIDIA GPU (swap `cpu` for
`cu130`).

```bash
.venv/bin/pip install -r requirements.txt --extra-index-url https://download.pytorch.org/whl/cpu
```

The models are downloaded once, by one script, into the caches the live server and the scribe read; neither of those
downloads a model by itself. `fast` fetches Whisper small.en (0.5 GB), for the CPU; `turbo` fetches large-v3-turbo
(1.6 GB), for a GPU. Both also fetch the command matcher's model (all-MiniLM-L6-v2, 90 MB) and the wake-word spotter's
(about 20 MB); Whisper's and the spotter's files are checked against their published SHA-256.

```bash
scripts/get_models.sh fast
```

### Run the demo

```bash
scripts/demo.sh
```

It picks `turbo` when PyTorch sees a GPU and `fast` otherwise (`scripts/demo.sh fast` chooses), starts the live server
on 127.0.0.1:8001, plays the clip, stops the server and prints the three files above, in about 30 s either way. It
exits 1 if the command wrote nothing. Everything it writes goes into `notes/demo/` (git ignores `notes/`). The clip
is checked against `server/SHA256SUMS` before it is played, and the one thing it may do is write notes there.

The voice is called Heart. `scripts/demo.sh bella` and `scripts/demo.sh puck` play the same words by two others.

These steps were run as written from a clean copy of the repository with an empty home folder (Python 3.12, CPU-only
PyTorch, Ubuntu 22.04 under WSL2): the install, the model download, the demo and the warmup.wav command below all
passed, and so did the unit tests and both evaluations.

To transcribe a file of your own, or the bundled `server/warmup.wav`, run the scribe on it directly. It prints the
folder each recording is saved in (`saved notes/demo/recordings/<date>/<time>/: note.md ...`), and exits 1 if the file
couldn't be read or the server never finished. The file must be named as the audio it is (`.wav`, `.mp3`, `.m4a`,
`.flac`, `.ogg`, `.opus`, `.webm` and a few more). Commands said in a file are shown and not run; adding
`--file-commands notebook --notebook DIR` lets them write notes into DIR, and nothing else:

```bash
.venv/bin/python -m s2t.scribe --start-server --preset fast --input server/warmup.wav --notes notes/demo/recordings --api-port 0
```

### Use it with the microphone

```bash
.venv/bin/python -m s2t.scribe --start-server
```

Speak after the high beep. "Computer, stop recording" or Ctrl+C ends the note; `--help` lists the options. On
Windows, `scripts/install_hotkey.sh` makes a Desktop shortcut whose Ctrl+Alt+F9 starts and stops recording, and
`scripts/install_notes.sh` one that opens the notes page.

What a spoken line would do, without saying it (it reads against made-up sample state: a few notes, three open
windows, a tracker's companies; the scribe reads against this computer's):

```bash
.venv/bin/python -m s2t.commands test "computer, type hello world into Notepad"
```

## What you can say

In a fresh checkout. Whatever you say without "computer" goes into the recording's note, a paragraph per pause, each
with the time it was said (`notes/<date>/<time>/note.md`), beside its transcript with start and end times
(`transcript.jsonl`) and its audio.

| Say "computer," and | What happens |
|---|---|
| "note: buy milk" | a line in today's journal page, with the time |
| "add to the shopping list: eggs" | a line in that note, which is made the first time it is named |
| "take notes on the planning meeting" ... "end the note" | what you say in between goes into that note |
| "open my notes" | every note, recording and transcript in the browser, on 127.0.0.1:8003, read only ([`s2t/notes_app.py`](s2t/notes_app.py)) |
| "copy that" | the speech just before it goes onto the Windows clipboard |
| "type hello world into Notepad" | those words are typed into that window |
| "dictation mode on" | every settled line is typed into the focused window, until "dictation mode off" |
| "choose a file", "use the file quarterly report" | a file is chosen for the commands that take one |
| "new paragraph" | a paragraph break in the note |
| "stop recording" | the note ends |

The notes are Markdown files in `~/notes` (actions.yaml `notebook: folder:`). [`actions.yaml`](actions.yaml) lists
every command as a rule, with what its options do; [`intents.yaml`](intents.yaml) gives the example sentences for
matching what the rules miss by meaning.

## What stays on this computer

- The servers listen on 127.0.0.1 only, unless told otherwise (`HOST` for the live server).
- A web page open in a browser on this computer can't use them either. The scribe's control API and the notes page
  refuse requests addressed to any other host name and requests from other web pages (by their Origin, WebSocket
  handshakes included), and take a change only with the header `X-S2T: 1`, which a web page can't send to them
  ([`s2t/guard.py`](s2t/guard.py)).
- Requests to programs on this computer go through no proxy and follow a redirect only to the same address, so a
  credential (the detector's key) can't be sent anywhere else ([`s2t/sinks/http.py`](s2t/sinks/http.py)).
- Model libraries are kept offline, and ONNX Runtime's usage reports are turned off (`s2t/config.py`).
  `scripts/offline_check.sh` is what found those reports, and checks that they stay off.
- Never committed (`.gitignore`): `notes/` (the scribe's sessions, with their audio), `profiles/`, `local.yaml`,
  `intents.local.yaml` (the phrases the scribe learns from you), `languages.local.yaml`, `adapters/`, audio files
  other than the synthetic clips in `server/`, model weights and logs.
- Models, logs and usage counts live in `~/.cache/s2t`, `~/.cache/whisper` and the Hugging Face cache. The usage
  counts hold labels and numbers, never the words said.
- All of this is about the code in this repo. A command you add yourself can start a program, and what that program
  sends is up to it.

No clip in `server/` is a recording of a person. All four were spoken on this computer, from the words written in
[`scripts/make_clips.sh`](scripts/make_clips.sh), by voices of the open speech model Kokoro-82M: the demo's three,
[`demo.wav`](server/demo.wav), [`demo-bella.wav`](server/demo-bella.wav) and [`demo-puck.wav`](server/demo-puck.wav),
on 2026-12-10, and [`warmup.wav`](server/warmup.wav), which warms the live server up, on 2026-12-11. Their checksums
are in [`server/SHA256SUMS`](server/SHA256SUMS), and a clip that doesn't match its line isn't played.

## Known limits

- It has been run on one setup: Ubuntu 22.04 under WSL2, with an RTX 3090 and on the CPU alone.
- Copying, typing into programs, the hotkey, the notes shortcut and the beeps need Windows, with this running in
  WSL2.
- Commands are English only: the rules, the example sentences and the wake-word model are English. The live server
  can write other languages (`server/live.sh --lang`), as captions and notes.
- A command needs a pause after it before it runs: 1.5 s for a fixed phrase, 4.5 s for one that takes your words.
  Enter in the scribe's terminal stands in for the pause.
- The matcher by meaning is a fallback, not a promise: it finds 62% of held-out phrases, so a wording the rules
  don't know may stay in the note as speech.
- How accurately Whisper hears is not measured here.
- A file played to the scribe can't run commands, apart from writing notes when it is allowed to: playing a
  recording back doesn't repeat what was done in it.
- Building the clips in `server/` again needs their voice model (`scripts/get_models.sh voices`, 0.35 GB).
- The commands for vimBot, the tracker and the AI-text detector are in the code, but need programs and settings this
  repo doesn't include, as [Only on the author's computer](#only-on-the-authors-computer) says.

## The parts

| Part | Where | What it does |
|---|---|---|
| The live server | `server/live.sh` | WhisperLiveKit with Whisper, on 127.0.0.1:8001; its header lists the presets and `--lang` |
| The scribe | `s2t/scribe.py` | the microphone to the live server, the wake word, the session's notes in `notes/<date>/<time>/`, and the commands |
| The commands | `actions.yaml`, `intents.yaml`, `s2t/commands.py`, `s2t/intents.py`, `s2t/dispatch.py` | the spoken commands as rules, example sentences for matching by meaning, and acting on them |
| What commands act on | `s2t/sinks/` | Windows, the notebook, and the tools only the author's computer has, below |
| The control API | `s2t/api.py` | start, stop and follow the scribe from other programs, on 127.0.0.1:8765 |
| The notes page | `s2t/notes_app.py` | your notes and sessions in the browser, and a folder of transcripts if you name one, on 127.0.0.1:8003, read only |
| Scripts | `scripts/` | the demo, the model download, the Windows hotkey and notes shortcuts, the microphone check, the smoke test and the offline check |

## Working on the code

Before a change goes in, these three should pass. CI runs the same
([`.github/workflows/checks.yml`](.github/workflows/checks.yml)).

```bash
.venv/bin/python -m unittest discover tests
```

```bash
.venv/bin/python -m s2t.commands eval
```

```bash
.venv/bin/python -m s2t.intents eval
```

The unit tests need neither a GPU nor Windows; those that need the matcher's model skip without it
(`requirements-ci.txt` is the light set CI installs for them: no PyTorch, no models). The tests and the commands
eval read `local.example.yaml`, so they cover every command, the author's tools included. Here the unit tests take
about a minute and each evaluation about five seconds. `scripts/smoke.sh` starts the live server on a spare port and
checks it end to end (`CUDA_VISIBLE_DEVICES= scripts/smoke.sh fast` on the CPU), and `scripts/offline_check.sh`
checks that nothing reaches the network while it runs; run those two after a change to the live server, the client
or anything that opens a connection.

Each module starts with a description of what it does and why. That text is the documentation of the code: when a
module changes, its description changes with it.

<details>
<summary><b>Every file in a line.</b> Where things are, grouped by what they do.</summary>

**Hearing**

| File | What it does |
|---|---|
| [`server/live.sh`](server/live.sh) | starts the live server: WhisperLiveKit with a Whisper preset, offline, on 127.0.0.1:8001 |
| [`server/vocab.txt`](server/vocab.txt), [`languages.yaml`](languages.yaml) | terms the live server should spell as written, and the languages `--lang` takes |
| [`s2t/capture.py`](s2t/capture.py) | the microphone (or a file, read as the kind of audio its name says) through FFmpeg, as 16 kHz mono audio, saved and kept in memory |
| [`s2t/clips.py`](s2t/clips.py), [`server/SHA256SUMS`](server/SHA256SUMS) | the check a clip of the repo's passes before it is played: the file that was reviewed, and plain audio; and the clips' checksums |
| [`s2t/client.py`](s2t/client.py) | streams the audio to the live server; makes live words, settled lines and final lines of its updates; reconnects |
| [`s2t/spotter.py`](s2t/spotter.py) | the keyword model that listens for "computer" |
| [`s2t/live_server.py`](s2t/live_server.py) | starts and stops the live server for a scribe run with `--start-server` |

**Reading a command**

| File | What it does |
|---|---|
| [`actions.yaml`](actions.yaml) | the commands as rules, and the scribe's settings. Its header explains every option of a rule |
| [`intents.yaml`](intents.yaml) | example sentences for each command, and what each command needs (its slots) |
| [`s2t/canon.py`](s2t/canon.py) | puts the several ways of naming one thing into one spelling |
| [`s2t/commands.py`](s2t/commands.py) | the grammar: finds the command at the end of a line. Also `python -m s2t.commands test` and `eval` |
| [`s2t/intents.py`](s2t/intents.py) | the matcher by meaning. Also `python -m s2t.intents test`, `eval`, `list` and `add` |
| [`s2t/slots.py`](s2t/slots.py) | checks a reading against what was said and what exists |
| [`s2t/when.py`](s2t/when.py) | spoken days and times: "by Friday", "tomorrow at 2" |
| [`s2t/guess.py`](s2t/guess.py) | on the author's computer, asks a local language model about words nothing matched |

**Acting on it**

| File | What it does |
|---|---|
| [`s2t/dispatch.py`](s2t/dispatch.py) | the dispatcher: when a command runs, that it runs once, that a file's commands don't, the scribe's questions and their answers. The largest module |
| [`s2t/sinks/notebook.py`](s2t/sinks/notebook.py) | named notes and the journal, as Markdown files |
| [`s2t/sinks/windows.py`](s2t/sinks/windows.py) | the Windows clipboard, typing, windows and browser pages, through one PowerShell process |
| [`s2t/sinks/file.py`](s2t/sinks/file.py), [`http.py`](s2t/sinks/http.py), [`shell.py`](s2t/sinks/shell.py) | append to a file, post to a program on this computer, run a program a rule names |
| [`s2t/files.py`](s2t/files.py) | choosing a file by voice |
| [`s2t/sinks/vim.py`](s2t/sinks/vim.py), [`vim_folder.py`](s2t/sinks/vim_folder.py), [`tracker.py`](s2t/sinks/tracker.py), [`detector.py`](s2t/sinks/detector.py), [`ai_report.py`](s2t/sinks/ai_report.py), [`s2t/jobs.py`](s2t/jobs.py) | the tools only the author's computer has, which need settings that aren't published |

**Around them**

| File | What it does |
|---|---|
| [`s2t/scribe.py`](s2t/scribe.py) | the program you run: wires the parts together, shows the words, takes the keys |
| [`s2t/notes.py`](s2t/notes.py) | a recording on disk: `transcript.jsonl` and `note.md` |
| [`s2t/notes_app.py`](s2t/notes_app.py), [`s2t/web/`](s2t/web/) | the notes page and its server |
| [`s2t/pages.py`](s2t/pages.py) | finds a page already open in a browser and brings it forward |
| [`s2t/api.py`](s2t/api.py) | the control API |
| [`s2t/guard.py`](s2t/guard.py) | who may use the two servers |
| [`s2t/config.py`](s2t/config.py) | the offline switches, and `local.yaml` read on top of `actions.yaml` |
| [`s2t/local_tools.py`](s2t/local_tools.py) | loads commands of your own from a folder outside the repo |
| [`s2t/launch.py`](s2t/launch.py) | follows a program as it starts, with an estimate from its earlier starts |
| [`s2t/usage.py`](s2t/usage.py) | counts what the commands are used for, without the words |

**Scripts**

| File | What it does |
|---|---|
| [`scripts/demo.sh`](scripts/demo.sh) | plays a clip through the live server and the scribe, and prints what came of it |
| [`scripts/get_models.sh`](scripts/get_models.sh) | downloads the models, once, and checks them |
| [`scripts/make_clips.sh`](scripts/make_clips.sh), [`scripts/speak.py`](scripts/speak.py) | build the clips in `server/` from the words written in the script, by three voices of Kokoro-82M |
| [`scripts/smoke.sh`](scripts/smoke.sh), [`offline_check.sh`](scripts/offline_check.sh) | check the live server end to end, and that nothing reaches the network |
| [`scripts/mic_check.sh`](scripts/mic_check.sh) | shows the microphone's level |
| [`scripts/install_hotkey.sh`](scripts/install_hotkey.sh), [`install_notes.sh`](scripts/install_notes.sh), [`scripts/win/`](scripts/win/) | the Windows shortcuts: Ctrl+Alt+F9 to record, and one that opens the notes page |
| [`scripts/env.sh`](scripts/env.sh) | finds the Python environment for the other scripts: `S2T_BIN` if set, else the active virtualenv, else this repo's `.venv`, else the active conda environment if it has WhisperLiveKit, else one named `s2t`, else the `python3` on the path |
| `scripts/vim_folder.sh`, `vim_folder.vim`, `vimbot_server.sh` | started for vimBot, which this repo doesn't include |

**Tests.** [`tests/`](tests/) has one file per module or behaviour, and three sets of lines: `commands_eval.yaml`,
`intents_eval.yaml` and `intents_heldout.yaml`.

</details>

<details>
<summary><b>One line, followed through the code.</b> "Here is my idea. Computer, copy that." from the microphone to the clipboard.</summary>

1. `Capture.run()` in `capture.py` reads audio frames from FFmpeg, appends them to `audio.wav` and keeps them.
2. `LiveClient.run()` in `client.py` sends the frames over a WebSocket and reads the server's updates. While the
   words still change, it calls `on_live`. Once the speaker has been quiet for `settle` seconds it calls
   `on_settled` with the line, and when the next line starts, `on_final`.
3. `Recording` in `scribe.py` is where those are wired. Each line first passes `Recording.spotted()`, which marks it
   when the spotter heard "computer" open it, then goes to `Dispatcher.settled()` or, through `Scribe.on_final()`,
   to `Dispatcher.final()`.
4. `Dispatcher.settled()` in `dispatch.py` asks `Grammar.trailing()` for the commands that end the line.
5. `Grammar.trailing()` in `commands.py` finds the wake word and the phrase after it, puts the phrase's names in one
   spelling (`canon.py`), and tries the rules, then `Intents.match()` (`intents.py`), with `Slots` (`slots.py`)
   checking each reading. Here the rule `copy (that|this)` matches, and the result is a `Command` with
   `do: clipboard`.
6. `Dispatcher._act()` looks in the recording's `History` to see whether this line's command already ran. If not, a
   switch such as "stop recording" takes effect at once, and any other command is queued.
7. `Dispatcher.run()` takes commands off the queue one at a time, and `Dispatcher._command()` carries each out: here
   `Windows.copy()` in `sinks/windows.py`, with "Here is my idea." as the text.
8. `Dispatcher.final()` returns what belongs in the note, the sentence without the command, and `Scribe._keep()`
   hands it to `Session.add()` in `notes.py`.

</details>

<details>
<summary><b>Try a line without saying it.</b> What a line makes, what a phrase is nearest to, and a whole recording from a file.</summary>

What a line makes, as Whisper would write it. It reads against made-up sample state (a few notes, three open
windows), where the scribe reads against this computer's:

```bash
.venv/bin/python -m s2t.commands test "computer, type hello world into Notepad"
```

After a line that says so, it prints:

```text
canonical: 'computer, type hello world into Notepad'
-> type text: 'hello world'
```

What a phrase is nearest to by meaning, with the scores:

```bash
.venv/bin/python -m s2t.intents test "jot down that the plumber called"
```

```text
normalized: 'jot down that the plumber called'
  0.59  notebook/journal         ~ 'jot down call the dentist back'
  0.58  notebook/add             ~ 'add call the plumber to my todo list'
  ...
-> no command
```

A whole recording without a microphone: the demo script plays an audio file to the scribe at the pace of speech,
and writes only into `notes/demo/`. Commands said in the file are shown and not run, except those that write notes,
which go into `notes/demo/notebook/`. Its second argument is the file, after the preset:

```bash
scripts/demo.sh fast server/warmup.wav
```

</details>

<details>
<summary><b>Add a command.</b> A rule, a try, example sentences, test lines, then the checks.</summary>

**1. Write the rule.** A rule goes under `commands:` in [`actions.yaml`](actions.yaml): what to say, as a regular
expression that must match the whole phrase, and what to do. This one appends the speech just before it to a file:

```yaml
  - say: 'log (?:this|that)'
    do: file
    path: ~/worklog.md
    text: last
```

"The build is green again. Computer, log that." then adds a line with the time and that sentence to `~/worklog.md`.
To pass on the words said with the command instead, name them in the pattern and leave `text:` out:

```yaml
  - say: 'log my mood as (?P<text>.+)'
    do: file
    path: ~/mood.md
```

`do: file` appends to a file, `do: http` posts the words as JSON to a program on this computer, and `do: shell` runs
a program the rule names with the words in place of `{text}`; none of the three needs any Python. The header of
`actions.yaml` lists the other actions and the options a rule can take: `runs_on`, `wait`, `bare` and the rest.
Rules are tried in order and the first match wins, so a rule with free words in it goes below the ones it could
swallow.

**2. Try it.**

```bash
.venv/bin/python -m s2t.commands test "computer, log that"
```

**3. Give it other wordings, if it should be found by meaning.** Add an entry to [`intents.yaml`](intents.yaml): a
name, a label for "Did you mean ...?", the rule it stands for and a handful of example sentences. If the command
needs something to exist or to have been said, list it under `slots:`; the header of [`s2t/slots.py`](s2t/slots.py)
has the types.

**4. Add lines to the sets.** In [`tests/commands_eval.yaml`](tests/commands_eval.yaml), lines that must make the
command and, where the phrase could be ordinary speech, lines that must not:

```yaml
  - {line: " That covers the budget. Computer, log that.", do: file, source: last}
```

Phrases for the matcher by meaning go into `tests/intents_eval.yaml`. Nothing goes into
`tests/intents_heldout.yaml` because of a result on it.

**5. Run the checks.** The unit tests include one that tries every example sentence against the rules
([`tests/test_collisions.py`](tests/test_collisions.py)). It fails when the new rule takes an example meant for
another command, or an existing rule takes one of the new examples, and says which.

**A new kind of action** needs code: a branch in `Dispatcher._command()` and, for anything beyond a few lines, a
module in `s2t/sinks/`. Commands that are only yours can stay out of the repo altogether, as
[Your own commands](#your-own-commands) says.

</details>

<details>
<summary><b>When nothing happens.</b> Where to look, and the usual causes.</summary>

| Look at | For |
|---|---|
| the scribe's window | lines starting `--` say what it did, or why it didn't: `heard "stop recording" without "computer", so not run` |
| `~/.cache/s2t/scribe.log` | the same status lines and the commands, kept; not the speech |
| `python -m s2t.commands test "<the line>"` | what that line makes: a command, a question, a refusal with its reason, or speech |
| `python -m s2t.usage` | counts of the commands that ran and how each ended, and of what was heard with the wake word but not run |
| `curl http://127.0.0.1:8765/status` | whether it is recording, and whether the matcher by meaning and the spotter are ready, loading or off |
| `~/.cache/s2t/live-server.log` | the live server, when the scribe started it |
| `scripts/mic_check.sh` | the microphone: a peak above 0.05 while you speak means the scribe will hear you |

The usual causes: the wake word wasn't heard, so the line is speech; the pause after the command wasn't long enough
yet (press Enter); more words followed the command without a pause, which makes it part of the dictation; or the
phrase matched no rule and was near no example.

</details>

<details>
<summary><b>The control API.</b> Start, stop and follow the scribe from another program.</summary>

The scribe serves a small API on 127.0.0.1:8765 (`--api-port`; 0 turns it off). The Windows hotkey uses it, and so
can any program on this computer:

| Request | What it does |
|---|---|
| `GET /status` | recording or not, the recording's folder, dictation mode, what is ready |
| `POST /start`, `/stop`, `/toggle` | starts or stops a recording |
| `POST /mode?dictation=true` | turns dictation mode on or off |
| `GET /last?n=5` | the last final lines |
| `WS /stream` | every final line, command and change of state as it happens, as JSON |

A request that changes something needs the header `X-S2T: 1`, which keeps web pages out (problem 6 under
[How it works](#how-it-works)):

```bash
curl -X POST -H 'X-S2T: 1' http://127.0.0.1:8765/toggle
```

The hotkey keeps its own copy of `scripts/win/s2t-toggle.ps1`, so after a change to that script, run
`scripts/install_hotkey.sh` again.

</details>

<details>
<summary><b>Ports, and what is written where.</b></summary>

| Port | What listens | Set by |
|---|---|---|
| 8001 | the live server | `PORT` for `server/live.sh`, `--url` for the scribe |
| 8765 | the scribe's control API | `--api-port` |
| 8003 | the notes page | `notebook: port:` in `actions.yaml` |
| 8790, 8796 | the smoke test's live server and control API | `SMOKE_PORT`, `SMOKE_API_PORT` |
| 8000, 8002, 8011 | the author's tracker, the AI-text detector and vimBot's model | `local.yaml` |

| Where | What |
|---|---|
| `notes/<date>/<time>/` in the repo | each recording: `audio.wav`, `transcript.jsonl`, `note.md`. Git ignores `notes/` |
| `~/notes` | the notebook's named notes and journal (`notebook: folder:`) |
| `~/.cache/s2t/` | logs, the usage counts, the matcher's cached vectors, the spotter's model |
| `~/.cache/whisper/` and the Hugging Face cache | Whisper's and the matcher's models |
| `intents.local.yaml` in the repo | phrases the scribe learned on this computer. Git ignores it, and the evaluations leave it out |
| `local.yaml` in the repo | this computer's own settings. Git ignores it; `local.example.yaml` shows its layout |

</details>

<details>
<summary><b>Ground rules.</b> Made-up test data, a held-out set that stays held out, and nothing downloaded by itself.</summary>

- **Everything in the tests is made up.** The names (Frostline, Acme), the notes and the lines were written for the
  tests. No recording, transcript or line from real use goes into the repo.
- **Nothing is tuned on the held-out set.** No example is added to `intents.yaml`, and no threshold moved, because
  of a result on `tests/intents_heldout.yaml`. It is only held out while that holds.
- **The tests reach no model server and nothing beyond this computer.** They set `S2T_GUESS=off`, use stand-ins for
  Windows and the author's tools, and read `local.example.yaml` in place of `local.yaml`, so they pass the same on
  any computer.
- **Nothing downloads by itself.** A new model is fetched by `scripts/get_models.sh`, with its checksum where one is
  published. If a change adds a library, run `scripts/offline_check.sh` to see what it connects to.
- **Audio isn't taken from a pull request.** A clip can't be read as a change to text, so it is built from
  `scripts/make_clips.sh` by whoever maintains the repo, and committed with its line in `server/SHA256SUMS`. CI
  fails a pull request that changes a binary file or those checksums.
- **A new command is safe for a file by default.** What a file says isn't carried out unless the command is on the
  short list in `s2t/dispatch.py` (`FILE_NOTEBOOK`), and nothing that reaches beyond the run's own folders belongs
  on it.
- **A server answers on 127.0.0.1 and goes through the guard.** A new endpoint that changes something needs the
  `X-S2T` header like the others.
- **Dictation stays out of the logs.** The usage log holds labels and counts, never words. The scribe's log holds
  its status lines and the commands, not what was dictated.

</details>

## Only on the author's computer

These are in the repo to show how they work, but each needs a program this repo doesn't include, and settings for it,
so they work only on the author's computer. The settings are in `local.yaml`, which isn't published;
`local.example.yaml` shows how it is laid out, with placeholder paths. On a computer without those settings, saying
one of their commands makes no command: the words stay in the note, as any words the scribe doesn't know do, nothing
asks about them, no model is asked what they mean, and the tracker is never contacted.

For these tools, this repo shows only the basic commands. Many more run on the author's computer from a folder of
local commands, which isn't published (see "Your own commands").

| Tool | The commands shown here | What it needs |
|---|---|---|
| vimBot | "computer, vim: …", "edit the clipboard", "type it" (vimBot's last result), and guesses at commands nothing matched | vimBot, a project of its own, with its model server and its MCP server |
| The tracker | "tracker task: …", "log a call with …: …", "open the tracker" and its pages | the author's tracker, a web app on the same computer |
| The AI-text detector | "check the file for AI", "check this recording for AI" and the like | the backend of [Open Text Detector](https://opentextdetector.com), someone else's project (Apache-2.0), on the same computer |

Three options of the live server need files of your own: a language's profile in `languages.local.yaml`, a model and
an example sentence for `--lang` (`languages.yaml` shows its form); `--speaker NAME` a voice adapter in
`adapters/NAME`; and the `turbo-ct2` and `max-ct2` presets CUDA 12 libraries, which `live.sh` tells you how to install
when they are missing.

## Your own commands

A folder named in `local.yaml` (`local_tools: <path>`) adds commands without touching this repo: its `actions.yaml`
rules and `intents.yaml` examples join this repo's, and its Python package `s2t_local` can give the dispatcher more
handlers, the slot checks more types, the rules more names for a thing, and the tracker's client more calls
(`s2t/local_tools.py` says how). The author's other commands live in such a folder; without one, the scribe is as this
repo has it.

A command that only appends to a file, posts to a program on this computer or starts a program you name needs no
Python at all: "Add a command", under [Working on the code](#working-on-the-code), shows the rule.

## Licence

The code is under the Apache License 2.0 (`LICENSE`). The models and the software it downloads keep their own
licences, listed below.

## Model licences

No model file is in this repo; each is downloaded once, outside it (`scripts/get_models.sh`). Each licence is as the
linked page states it, read on 2026-11-29 (Kokoro's on 2026-12-10).

| Model | Used for | Licence |
|---|---|---|
| [Whisper](https://github.com/openai/whisper) large-v3-turbo, or small and large-v3 by preset | live captions | MIT, for the code and the weights |
| [Silero VAD](https://github.com/snakers4/silero-vad), as bundled in WhisperLiveKit | finding speech | MIT |
| [all-MiniLM-L6-v2](https://huggingface.co/sentence-transformers/all-MiniLM-L6-v2) | matching commands by meaning | Apache-2.0 |
| sherpa-onnx-kws-zipformer-gigaspeech-3.3M-2024-01-01, from [its author's repo](https://github.com/pkufool/keyword-spotting-models) | hearing "computer" | Apache-2.0; trained on [GigaSpeech](https://huggingface.co/datasets/speechcolab/gigaspeech), whose terms of access allow non-commercial research and education only |
| [Kokoro-82M](https://huggingface.co/hexgrad/Kokoro-82M), as sherpa-onnx packs it (kokoro-multi-lang-v1_0) | speaking the clips in `server/`, only when they are built | Apache-2.0 |
| [Qwen3-ASR 1.7B](https://huggingface.co/Qwen/Qwen3-ASR-1.7B), the optional `qwen3` preset | live captions | Apache-2.0 |
| [Voxtral Mini 4B Realtime](https://huggingface.co/mistralai/Voxtral-Mini-4B-Realtime-2602), the optional `voxtral` preset | live captions | Apache-2.0 |

The live server is [WhisperLiveKit](https://github.com/QuentinFuxa/WhisperLiveKit) (Apache-2.0), and the wake word
runs on [sherpa-onnx](https://github.com/k2-fsa/sherpa-onnx) (Apache-2.0). The model behind vim edits and behind
guesses at an unmatched command is vimBot's, in its own repo.
