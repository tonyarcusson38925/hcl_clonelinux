#!/usr/bin/env bash
set -euo pipefail

PREFIX="${HOME}/.local/share/hcl-linux"
BIN_DIR="${HOME}/.local/bin"
PURGE=0

usage() {
  cat <<EOF
Usage: ./uninstall.sh [OPTIONS]

Uninstall HCL Linux desktop entry, hicolor icons, CLI symlink, and installed app directory.

Options:
  --prefix DIR     Installation directory (default: ~/.local/share/hcl-linux)
  --bin-dir DIR    Directory containing the 'hcl' symlink (default: ~/.local/bin)
  --purge          Also remove saved lab projects under <prefix>/projects
  -h, --help       Show this help
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --prefix)
      PREFIX="$2"; shift 2 ;;
    --bin-dir)
      BIN_DIR="$2"; shift 2 ;;
    --purge)
      PURGE=1; shift ;;
    -h|--help)
      usage; exit 0 ;;
    *)
      echo "Unknown option: $1" >&2
      usage; exit 1 ;;
  esac
done

if [[ -x "$PREFIX/hcl" ]]; then
  "$PREFIX/hcl" install-desktop --uninstall || true
fi

if [[ -L "$BIN_DIR/hcl" ]] || [[ -f "$BIN_DIR/hcl" ]]; then
  rm -f "$BIN_DIR/hcl"
  echo "Removed CLI link: $BIN_DIR/hcl"
fi

if [[ -d "$PREFIX" ]]; then
  if [[ "$PURGE" -eq 1 ]]; then
    rm -rf "$PREFIX"
    echo "Removed installation directory (including projects): $PREFIX"
  else
    for item in hcl pyproject.toml README.md install.sh uninstall.sh hcl_linux tests assets; do
      rm -rf "$PREFIX/$item"
    done
    if [[ -d "$PREFIX/projects" ]] && [[ -z "$(ls -A "$PREFIX/projects" 2>/dev/null || true)" ]]; then
      rmdir "$PREFIX/projects" || true
      rmdir "$PREFIX" 2>/dev/null || true
    fi
    echo "Uninstalled HCL Linux files from: $PREFIX"
  fi
fi
