#!/usr/bin/env bash
set -euo pipefail

SRC_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PREFIX="${HOME}/.local/share/hcl-linux"
BIN_DIR="${HOME}/.local/bin"
IN_PLACE=0
NO_DESKTOP=0
CHECK_ONLY=0

usage() {
  cat <<EOF
Usage: ./install.sh [OPTIONS]

Install HCL Linux (H3C Cloud Lab emulator + GTK4 GUI + desktop icons).

Options:
  --prefix DIR     Installation directory (default: ~/.local/share/hcl-linux)
  --bin-dir DIR    Directory for the 'hcl' symlink (default: ~/.local/bin)
  --in-place       Do not copy files; wire symlink & .desktop to current directory
  --no-desktop     Skip installing ~/.local/share/applications/ .desktop & icons
  --check          Check host runtime dependencies and exit
  -h, --help       Show this help
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --prefix)
      PREFIX="$2"; shift 2 ;;
    --bin-dir)
      BIN_DIR="$2"; shift 2 ;;
    --in-place)
      IN_PLACE=1; shift ;;
    --no-desktop)
      NO_DESKTOP=1; shift ;;
    --check)
      CHECK_ONLY=1; shift ;;
    -h|--help)
      usage; exit 0 ;;
    *)
      echo "Unknown option: $1" >&2
      usage; exit 1 ;;
  esac
done

check_deps() {
  local missing=0
  echo "==> Checking runtime dependencies..."
  for bin in python3 qemu-system-x86_64 qemu-img; do
    if command -v "$bin" >/dev/null 2>&1; then
      echo "  [OK] $bin -> $(command -v "$bin")"
    else
      echo "  [MISSING] $bin" >&2
      missing=1
    fi
  done

  if [[ -e /dev/kvm ]] && [[ -r /dev/kvm ]] && [[ -w /dev/kvm ]]; then
    echo "  [OK] /dev/kvm accessible (KVM hardware acceleration enabled)"
  elif [[ -e /dev/kvm ]]; then
    echo "  [WARN] /dev/kvm exists but current user lacks rw access (sudo usermod -aG kvm \$USER)"
  else
    echo "  [WARN] /dev/kvm not found (QEMU will fall back to slower software emulation)"
  fi

  if python3 -c "import gi, cairo; gi.require_version('Gtk','4.0'); gi.require_version('Rsvg','2.0'); gi.require_version('Vte','3.91'); from gi.repository import Gtk, Rsvg, Vte" >/dev/null 2>&1; then
    echo "  [OK] PyGObject + GTK4 + librsvg + VTE 3.91 + PyCairo"
  else
    echo "  [WARN] GTK4 GUI bindings incomplete (CLI mode still works, GUI needs PyGObject/GTK4/librsvg/VTE)"
  fi

  if [[ "$missing" -ne 0 ]]; then
    cat >&2 <<'HINTS'

Install missing core dependencies for your distribution:
  Fedora / RHEL:  sudo dnf install qemu-system-x86 qemu-img python3-gobject gtk4 librsvg2 vte291-gtk4 python3-cairo
  Arch Linux:     sudo pacman -S qemu-desktop python-gobject gtk4 librsvg vte4 python-cairo
  Debian/Ubuntu:  sudo apt install qemu-system-x86 qemu-utils python3-gi gir1.2-gtk-4.0 gir1.2-rsvg-2.0 gir1.2-vte-3.91 python3-cairo
HINTS
    return 1
  fi
  return 0
}

check_deps
if [[ "$CHECK_ONLY" -eq 1 ]]; then
  exit 0
fi

TARGET_DIR="$PREFIX"
if [[ "$IN_PLACE" -eq 1 ]] || [[ "$(realpath -m "$PREFIX")" == "$(realpath -m "$SRC_DIR")" ]]; then
  TARGET_DIR="$SRC_DIR"
  echo "==> Configuring in-place at: $TARGET_DIR"
else
  echo "==> Installing files into: $TARGET_DIR"
  mkdir -p "$TARGET_DIR"
  for item in hcl pyproject.toml README.md install.sh uninstall.sh hcl_linux tests; do
    if [[ -e "$SRC_DIR/$item" ]]; then
      rm -rf "$TARGET_DIR/$item"
      cp -a "$SRC_DIR/$item" "$TARGET_DIR/$item"
    fi
  done
  if [[ -d "$SRC_DIR/assets" ]]; then
    mkdir -p "$TARGET_DIR/assets"
    cp -a "$SRC_DIR/assets/." "$TARGET_DIR/assets/"
  fi
  find "$TARGET_DIR/hcl_linux" -name '__pycache__' -type d -exec rm -rf {} + 2>/dev/null || true
fi

mkdir -p "$TARGET_DIR/projects"
chmod +x "$TARGET_DIR/hcl" "$TARGET_DIR/install.sh" "$TARGET_DIR/uninstall.sh" 2>/dev/null || true

mkdir -p "$BIN_DIR"
ln -sf "$TARGET_DIR/hcl" "$BIN_DIR/hcl"
echo "==> Linked CLI: $BIN_DIR/hcl -> $TARGET_DIR/hcl"

if [[ "$NO_DESKTOP" -eq 0 ]]; then
  "$TARGET_DIR/hcl" install-desktop
fi

if ! echo ":$PATH:" | grep -q ":$BIN_DIR:"; then
  echo ""
  echo "Note: $BIN_DIR is not in your PATH. Add it or run: $BIN_DIR/hcl"
fi

echo ""
echo "Installation complete!"
echo "  Launch GUI:  hcl gui"
echo "  CLI models:  hcl models"
echo "  Uninstall:   $TARGET_DIR/uninstall.sh --prefix '$TARGET_DIR' --bin-dir '$BIN_DIR'"
