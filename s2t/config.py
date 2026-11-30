"""Settings shared by the s2t programs.

no_telemetry() turns off the usage reports of the libraries s2t loads, always. ONNX Runtime (WhisperLiveKit's voice
detector in the server; the speaker voiceprints that also used it moved to the transcriber) otherwise reports each
new model session to mobile.events.data.microsoft.com, and it reads its switch only when it is first imported, so
this runs from s2t/__init__.py: python -m s2t.<tool> imports the package before anything else.
scripts/offline_check.sh found the reports and checks they stay off.

offline() also keeps model libraries from downloading: the same switches server/live.sh sets, so whatever a
program loads comes from the local caches or fails. S2T_OFFLINE=0 lifts it, for a deliberate one-time download.

with_local() reads local.yaml, this computer's own settings (its folders and the programs it starts), on top of
actions.yaml's. The scribe, the notes page and the usage counts read it; the tests and the evals read actions.yaml
alone. Git ignores local.yaml, and local.example.yaml shows its keys.
"""
import os

NO_TELEMETRY = {
    "ORT_DISABLE_TELEMETRY": "1",
    "HF_HUB_DISABLE_TELEMETRY": "1",
    "DO_NOT_TRACK": "1",
}
NO_DOWNLOADS = {
    "HF_HUB_OFFLINE": "1",
    "TRANSFORMERS_OFFLINE": "1",
    "HF_DATASETS_OFFLINE": "1",
    "WANDB_MODE": "disabled",
    "WANDB_DISABLED": "true",
}


def no_telemetry():
    for var, value in NO_TELEMETRY.items():
        os.environ.setdefault(var, value)


def offline():
    no_telemetry()
    if os.environ.get("S2T_OFFLINE", "1") != "0":
        os.environ.update(NO_DOWNLOADS)


LOCAL = "local.yaml"  # beside actions.yaml


def with_local(config, actions, local=None):
    """config, the settings read from the file `actions`, with local.yaml beside that file (or the file `local`) read
    on top when there is one: each section there replaces the same keys of that section here and leaves the others,
    and any other value replaces this one whole. A `local` file given by name has to be there."""
    path = local or os.path.join(os.path.dirname(os.path.abspath(actions)), LOCAL)
    try:
        with open(path, encoding="utf-8") as f:
            import yaml  # only here, so that importing s2t for no_telemetry() stays light
            mine = yaml.safe_load(f) or {}
    except FileNotFoundError:
        if local:
            raise
        return config
    if not isinstance(mine, dict):
        raise ValueError(f"{path}: sections of settings expected, as in actions.yaml")
    merged = dict(config)
    for key, value in mine.items():
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key] = {**merged[key], **value}
        else:
            merged[key] = value
    return merged
