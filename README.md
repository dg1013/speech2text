# speech2text

A voice interface that runs on this computer. Say "computer" and a command, and the scribe acts on it: a line in a
note, words typed into a Windows program, a file chosen, and, on the author's computer, a vim edit through vimBot or
an entry in the tracker. Everything else you say goes into the session's notes. Speech is turned into text by a
Whisper server on this computer.

The transcription of recordings, the Malayalam–English Whisper fine-tune and the research transcriber are in a repo
of their own, transcriber. The notes page here lists the transcripts it writes.

## The parts

| Part | Where | What it does |
|---|---|---|
| The live server | `server/live.sh` | WhisperLiveKit with Whisper, on 127.0.0.1:8001; its header lists the presets and `--lang` |
| The scribe | `s2t/scribe.py` | the microphone to the live server, the wake word, the session's notes in `notes/<date>/<time>/`, and the commands |
| The commands | `actions.yaml`, `intents.yaml` | the spoken commands as rules, and example sentences for matching by meaning |
| What commands act on | `s2t/sinks/` | Windows, the notebook, and the author's own tools below |
| The notes page | `s2t/notes_app.py` | your notes, sessions and transcripts in the browser, on 127.0.0.1:8003, read only |
| Scripts | `scripts/` | the Windows hotkey and notes shortcuts, the microphone check, the smoke test and the offline check |

## What works out of the box

On WSL2, in the conda environment described under "Running it":

- the live server and the scribe's notes of each session
- the notebook and journal: "computer, note: buy milk", "add to the shopping list: eggs", "take notes on the Frostline
  meeting", "open my notes"
- copying or typing what you said into a Windows program: "copy that", "type it into Notepad"
- choosing a file: "choose a file", "use the file quarterly report"
- dictation mode, and the notes page

## Only on the author's computer

These are in the repo to show how they work, but they need tools and files that exist only on the author's computer,
so they won't work out of the box. Their settings are in `local.yaml`, which isn't published; `local.example.yaml`
shows how it is laid out, with placeholder paths. On a computer without those settings, saying one of their commands
makes no command: the words stay in the note, as any words the scribe doesn't know do, nothing asks about them, and
no model is asked what they mean.

For the author's own tools, this repo shows only the basic commands. Many more run on the author's computer from a
folder of local commands, which isn't published (see "Your own commands").

| Tool | The commands shown here | What it needs |
|---|---|---|
| vimBot | "computer, vim: …", "edit the clipboard", and guesses at commands nothing matched | the author's vimBot, with its model server and its MCP server |
| The tracker | "tracker task: …", "log a call with …: …", "open the tracker" and its pages | the author's tracker, a web app on the same computer |
| The AI-text detector | "check the file for AI", "check this note for AI" and the like | the author's detector backend |
| The resume review | "check suitability for … using the resume …" | Claude Code with the author's review skill, and the tracker |

The live server's `--lang ml` is the same: it uses the author's Malayalam–English fine-tune, whose weights aren't
published (the transcriber's `train/finetune_codeswitch.py` rebuilds it). Two other options need files of your own:
`--speaker NAME` a voice adapter in `adapters/NAME`, of which none is published, and the `turbo-ct2` and `max-ct2`
presets CUDA 12 libraries, which `live.sh` tells you how to install when they are missing.

## Your own commands

A folder named in `local.yaml` (`local_tools: <path>`) adds commands without touching this repo: its `actions.yaml`
rules and `intents.yaml` examples join this repo's, and its Python package `s2t_local` can give the dispatcher more
handlers, the slot checks more types and the tracker's client more calls (`s2t/local_tools.py` says how). The
author's other commands live in such a folder; without one, the scribe is as this repo has it.

## Running it

It runs in the conda environment `s2t` (Python 3.12, PyTorch, WhisperLiveKit 0.2.26, sherpa-onnx 1.13.8), from this
folder, on WSL2 with a GPU.

1. Start a session:

   ```bash
   python -m s2t.scribe --start-server
   ```

   `--start-server` runs `server/live.sh` when no live server answers, and stops it when the scribe quits.
   `--input FILE` plays an audio file instead of the microphone, and `--help` lists the rest.
2. Optional: `scripts/install_hotkey.sh` makes the Desktop shortcut "s2t record": Ctrl+Alt+F9 starts or stops
   recording, and starts a scribe when none is running. `scripts/install_notes.sh` makes "s2t notes", which opens
   the notes page.

What a spoken line would do on this computer, without running it:

```bash
python -m s2t.commands test "computer, add to the shopping list: eggs"
```

Tests and checks, in the same environment. The tests and the commands eval read `local.example.yaml`, so they cover
every command on any computer, the author's tools included.

```bash
python -m unittest discover tests
```

```bash
python -m s2t.commands eval
```

```bash
python -m s2t.intents eval
```

`scripts/smoke.sh` starts the live server on a spare port and transcribes `server/warmup.wav` three ways, and
`scripts/offline_check.sh` checks that nothing reaches the network while it runs.

## What stays on this computer

- The servers listen on 127.0.0.1 only, unless told otherwise (`HOST` for the live server). Model libraries are
  kept offline, and ONNX Runtime's usage reports are turned off (`s2t/config.py`).
- Never committed (`.gitignore`): `notes/` (the scribe's sessions, with their audio), `profiles/`, `local.yaml`,
  `intents.local.yaml` (the phrases the scribe learns from you), `names-allow.txt`, audio files, model weights and
  logs.
- Models, logs and usage counts live in `~/.cache/s2t` and the Hugging Face cache.
- On the author's computer, one command sends something off it: "Computer, check suitability for … using the
  resume …" opens Claude Code, which runs in the cloud, so that resume and the job's posting are sent to it.

The clips in `server/` were spoken on this computer by voices of the open speech model Kokoro-82M, from the words
written in `scripts/make_clips.sh`: the demo's three on 2026-12-10, and `warmup.wav`, which warms the live server up,
on 2026-12-11.

## Licence

The code is under the Apache License 2.0 (`LICENSE`). The models and the software it downloads keep their own
licences, listed below.

## Model licences

No model file is in this repo; each is downloaded once, outside it. Each licence is as the linked page states it,
read on 2026-11-29.

| Model | Used for | Licence |
|---|---|---|
| [Whisper](https://github.com/openai/whisper) large-v3-turbo, or small and large-v3 by preset | live captions | MIT, for the code and the weights |
| [Silero VAD](https://github.com/snakers4/silero-vad), as bundled in WhisperLiveKit | finding speech | MIT |
| [all-MiniLM-L6-v2](https://huggingface.co/sentence-transformers/all-MiniLM-L6-v2) | matching commands by meaning | Apache-2.0 |
| sherpa-onnx-kws-zipformer-gigaspeech-3.3M-2024-01-01, from [its author's repo](https://github.com/pkufool/keyword-spotting-models) | hearing "computer" | Apache-2.0; trained on [GigaSpeech](https://huggingface.co/datasets/speechcolab/gigaspeech), whose terms of access allow non-commercial research and education only |
| [Qwen3-ASR 1.7B](https://huggingface.co/Qwen/Qwen3-ASR-1.7B), the optional `qwen3` preset | live captions | Apache-2.0 |
| [Voxtral Mini 4B Realtime](https://huggingface.co/mistralai/Voxtral-Mini-4B-Realtime-2602), the optional `voxtral` preset | live captions | Apache-2.0 |

The live server is [WhisperLiveKit](https://github.com/QuentinFuxa/WhisperLiveKit) (Apache-2.0), and the wake word
runs on [sherpa-onnx](https://github.com/k2-fsa/sherpa-onnx) (Apache-2.0). The model behind vim edits and behind
guesses at an unmatched command is vimBot's, in its own repo.
