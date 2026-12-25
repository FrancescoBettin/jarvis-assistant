#!/bin/bash
# Installa Jarvis su Mac, o lo aggiorna. Nel Terminale:
#   /bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/FrancescoBettin/jarvis-assistant/master/installa.sh)"
# Lanciato dalla cartella del progetto (bash installa.sh) installa quella, senza scaricare nulla.
set -euo pipefail

stop() {
  echo "Installazione interrotta. $1" >&2
  exit 1
}

main() {
  [ "$(uname -s)" = Darwin ] || stop "Questo script è per Mac: su Windows c'è installa.ps1."
  # Con il Terminale in Rosetta uname direbbe x86_64 anche su Apple Silicon
  [ "$(sysctl -n hw.optional.arm64 2>/dev/null || echo 0)" = 1 ] ||
    stop "Serve un Mac con processore Apple (M1 o successivo)."
  [ "$(sw_vers -productVersion | cut -d. -f1)" -ge 14 ] || stop "Serve macOS 14 o successivo."

  # 1. Il programma
  local here folder work
  here="$(cd "$(dirname "${BASH_SOURCE[0]:-}")" 2>/dev/null && pwd || true)"
  if [ -n "${BASH_SOURCE[0]:-}" ] && [ -f "$here/pyproject.toml" ]; then
    folder="$here"
  else
    folder="$HOME/Jarvis"
    [ ! -e "$folder/.git" ] || stop "$folder è una copia git: aggiornala con git pull."
    if [ -e "$folder" ] && [ ! -d "$folder/src/jarvis" ]; then
      stop "La cartella $folder esiste già e non contiene Jarvis: spostala e riprova."
    fi
    echo "Scarico Jarvis in $folder..."
    work="$(mktemp -d)"
    curl -fsSL https://github.com/FrancescoBettin/jarvis-assistant/archive/refs/heads/master.tar.gz |
      tar -xz -C "$work"
    mkdir -p "$folder"
    # Il codice vecchio va via tutto; .env, data e models non sono nell'archivio e restano
    rm -rf "$folder/src"
    cp -R "$work/jarvis-assistant-master/." "$folder/"
    rm -rf "$work"
  fi

  # 2. uv, che pensa a Python e alle librerie
  local uv
  uv="$(command -v uv || true)"
  if [ -z "$uv" ]; then
    echo "Installo uv..."
    curl -LsSf https://astral.sh/uv/install.sh | sh
    uv="$HOME/.local/bin/uv"
    [ -x "$uv" ] || stop "uv non installato: https://docs.astral.sh/uv/getting-started/installation/"
  fi

  cd "$folder"
  echo "Installo Python e le librerie: qualche minuto..."
  "$uv" sync --locked --no-dev --inexact ||
    stop "Le librerie non si sono installate: il motivo è qui sopra."

  # 3. Le domande
  exec .venv/bin/python -m jarvis --configura
}

main
