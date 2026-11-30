#!/usr/bin/env bash
# Opens vim on FILE, kept to FOLDER, as the vim server NAME: the scribe's "computer, edit the clipboard" runs this
# in a new terminal window (s2t/sinks/vim_folder.py). Restricted mode (-Z) leaves out shell commands, Python and
# :terminal; --clean leaves out ~/.vimrc and plugins; -n and -i NONE leave out swap and viminfo files; and
# scripts/vim_folder.vim refuses to open, read, write or append to any file outside FOLDER.
#
# Usage:  scripts/vim_folder.sh FOLDER FILE NAME

set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
[ $# -eq 3 ] || { echo "usage: $0 FOLDER FILE NAME" >&2; exit 2; }
export S2T_FOLDER="$1"
cd "$1"
exec vim --clean -Z -n -i NONE --servername "$3" -S "$HERE/vim_folder.vim" -- "$2"
