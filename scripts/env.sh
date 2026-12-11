# Sourced by the scripts here and server/live.sh: S2T_BIN, the bin folder of the Python environment they run.
# S2T_BIN if set; else the active virtualenv; else this repo's .venv; else the active conda environment, if it has
# WhisperLiveKit; else a conda environment named s2t; else the python3 on PATH.
if [ -z "${S2T_BIN:-}" ]; then
  _s2t_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
  if [ -n "${VIRTUAL_ENV:-}" ]; then S2T_BIN="$VIRTUAL_ENV/bin"
  elif [ -x "$_s2t_root/.venv/bin/python" ]; then S2T_BIN="$_s2t_root/.venv/bin"
  elif [ -n "${CONDA_PREFIX:-}" ] && [ -x "$CONDA_PREFIX/bin/wlk" ]; then S2T_BIN="$CONDA_PREFIX/bin"
  elif [ -x "$HOME/miniconda3/envs/s2t/bin/python" ]; then S2T_BIN="$HOME/miniconda3/envs/s2t/bin"
  else S2T_BIN="$(dirname "$(command -v python3 || echo /usr/bin/python3)")"
  fi
  unset _s2t_root
fi
export S2T_BIN
