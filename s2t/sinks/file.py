"""Append speech to a text file, such as a note in an Obsidian vault on the Windows side (/mnt/c/...)."""
import datetime
import os


def append(path, text, when=None):
    path = os.path.expanduser(path)
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    when = when or datetime.datetime.now()
    with open(path, "a", encoding="utf-8") as f:
        f.write(f"- {when:%Y-%m-%d %H:%M} {' '.join(text.split())}\n")
