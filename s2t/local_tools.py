"""Commands of your own, kept outside this repo. A folder named in local.yaml (`local_tools: <path>`) may hold:

    actions.yaml    rules, as in this repo's actions.yaml (`commands:`): each goes after this repo's last rule of the
                    same `do:`, in the folder's order, and one whose `do:` has no rule here goes before them all, or,
                    with `after: <do>`, after the last rule of that `do:` (for a catch-all, which must leave this
                    repo's rules what they read)
    intents.yaml    intents, as in this repo's intents.yaml (`intents:`), matched by meaning beside its own
    s2t_local/      a Python package, imported once. Importing it may add to this repo's tables: slot types and their
                    checks (s2t/slots.py), more names for a thing (s2t/canon.py add()) and the tracker's words
                    (s2t/sinks/tracker.py), each table marked so. Its MIXINS are classes the dispatcher is built
                    with (s2t/dispatch.py make()), whose methods may extend the dispatcher's own and call super();
                    its TRACKER is the tracker's client to use, with more calls than s2t/sinks/tracker.py's Tracker.

Your own settings for them go in local.yaml beside the folder's name. Without the setting, or without the folder,
nothing changes.
"""
import importlib
import os
import sys

import yaml

PACKAGE = "s2t_local"


def folder(config):
    """The folder of your own commands, or None when local.yaml names none, or names one that isn't there."""
    path = (config or {}).get("local_tools")
    path = os.path.expanduser(str(path)) if path else None
    return path if path and os.path.isdir(path) else None


def rules(config):
    """The folder's rules: [] without it."""
    path = folder(config)
    file = os.path.join(path, "actions.yaml") if path else None
    if not file or not os.path.exists(file):
        return []
    with open(file, encoding="utf-8") as f:
        return list((yaml.safe_load(f) or {}).get("commands") or [])


def placed(config, commands):
    """This repo's rules with the folder's among them: each after the last rule here of the same `do:`, and those
    of a `do:` with no rule here before them all, or after the last rule of the `do:` they name (after:)."""
    own = rules(config)
    here = {rule.get("do") for rule in commands}
    new = [rule for rule in own if rule.get("do") not in here]
    out = [rule for rule in new if rule.get("after") not in here] + list(commands)
    for do in dict.fromkeys(rule.get("do") for rule in own if rule.get("do") in here):
        at = max(i for i, rule in enumerate(out) if rule.get("do") == do and not any(rule is r for r in own)) + 1
        out[at:at] = [rule for rule in own if rule.get("do") == do]
    for do in dict.fromkeys(rule["after"] for rule in new if rule.get("after") in here):
        at = max(i for i, rule in enumerate(out) if rule.get("do") == do) + 1
        out[at:at] = [rule for rule in new if rule.get("after") == do]
    return out


def intents_file(config):
    """The folder's intents.yaml, or None."""
    path = folder(config)
    file = os.path.join(path, "intents.yaml") if path else None
    return file if file and os.path.exists(file) else None


def package(config):
    """The folder's Python package, imported (which may add to this repo's tables); None without one."""
    path = folder(config)
    if not path or not os.path.isdir(os.path.join(path, PACKAGE)):
        return None
    if path not in sys.path:
        sys.path.insert(0, path)
    return importlib.import_module(PACKAGE)


def mixins(config):
    """The classes the dispatcher is built with, the folder's first: () without it."""
    module = package(config)
    return tuple(getattr(module, "MIXINS", ())) if module else ()


def tracker(config):
    """The tracker's client class: the folder's, else s2t/sinks/tracker.py's Tracker."""
    from s2t.sinks.tracker import Tracker
    module = package(config)
    return getattr(module, "TRACKER", Tracker) if module else Tracker
