"""Application SVG/PNG icon generation and FreeDesktop (.desktop) integration."""

import os
from pathlib import Path
import shutil
import subprocess

from hcl_linux.config import AssetPaths


APP_ID = "org.hcllinux.HclLinux"
PNG_ICON_SIZES = (48, 64, 128, 256)

HCL_LINUX_ICON_SVG = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 128 128" width="128" height="128">
  <defs>
    <linearGradient id="bgLip" x1="0" y1="0" x2="0" y2="1">
      <stop offset="0%" stop-color="#0f172a"/>
      <stop offset="100%" stop-color="#04070f"/>
    </linearGradient>
    <radialGradient id="bgFace" cx="50%" cy="26%" r="76%">
      <stop offset="0%" stop-color="#273957"/>
      <stop offset="55%" stop-color="#131d32"/>
      <stop offset="100%" stop-color="#0a101e"/>
    </radialGradient>
    <linearGradient id="rimHighlight" x1="0" y1="0" x2="0" y2="1">
      <stop offset="0%" stop-color="#cbd5e1" stop-opacity="0.52"/>
      <stop offset="28%" stop-color="#64748b" stop-opacity="0.16"/>
      <stop offset="100%" stop-color="#020617" stop-opacity="0.45"/>
    </linearGradient>
    <linearGradient id="cloudArchGrad" x1="5%" y1="70%" x2="95%" y2="65%">
      <stop offset="0%" stop-color="#f97316"/>
      <stop offset="32%" stop-color="#ef4444"/>
      <stop offset="60%" stop-color="#facc15"/>
      <stop offset="84%" stop-color="#22c55e"/>
      <stop offset="100%" stop-color="#10b981"/>
    </linearGradient>
    <linearGradient id="cloudBaseGrad" gradientUnits="userSpaceOnUse" x1="36" y1="77" x2="93" y2="77">
      <stop offset="0%" stop-color="#f97316"/>
      <stop offset="18%" stop-color="#0ea5e9"/>
      <stop offset="82%" stop-color="#38bdf8"/>
      <stop offset="100%" stop-color="#22c55e"/>
    </linearGradient>
    <linearGradient id="routerGrad" x1="0" y1="0" x2="0" y2="1">
      <stop offset="0%" stop-color="#38bdf8"/>
      <stop offset="100%" stop-color="#0284c7"/>
    </linearGradient>
    <linearGradient id="switchGrad" x1="0" y1="0" x2="0" y2="1">
      <stop offset="0%" stop-color="#34d399"/>
      <stop offset="100%" stop-color="#059669"/>
    </linearGradient>
    <clipPath id="cardClip">
      <rect x="10" y="8" width="108" height="108" rx="24"/>
    </clipPath>
    <filter id="cloudGlow" x="-20%" y="-20%" width="140%" height="140%">
      <feGaussianBlur stdDeviation="2.6" result="blur"/>
      <feMerge>
        <feMergeNode in="blur"/>
        <feMergeNode in="SourceGraphic"/>
      </feMerge>
    </filter>
  </defs>

  <!-- Ground shadow & 3D GNOME HIG card lip -->
  <rect x="10" y="13.5" width="108" height="108" rx="24" fill="#000000" fill-opacity="0.34"/>
  <rect x="10" y="11" width="108" height="108" rx="24" fill="url(#bgLip)"/>
  <rect x="10" y="8" width="108" height="108" rx="24" fill="url(#bgFace)"/>

  <!-- Subtle blueprint grid inside squircle -->
  <g clip-path="url(#cardClip)" stroke="#38bdf8" stroke-opacity="0.075" stroke-width="1">
    <line x1="28" y1="8" x2="28" y2="116"/>
    <line x1="46" y1="8" x2="46" y2="116"/>
    <line x1="64" y1="8" x2="64" y2="116"/>
    <line x1="82" y1="8" x2="82" y2="116"/>
    <line x1="100" y1="8" x2="100" y2="116"/>
    <line x1="10" y1="26" x2="118" y2="26"/>
    <line x1="10" y1="44" x2="118" y2="44"/>
    <line x1="10" y1="62" x2="118" y2="62"/>
    <line x1="10" y1="80" x2="118" y2="80"/>
    <line x1="10" y1="98" x2="118" y2="98"/>
  </g>

  <rect x="10.75" y="8.75" width="106.5" height="106.5" rx="23.25" fill="none" stroke="url(#rimHighlight)" stroke-width="1.5"/>

  <!-- Cloud interior & rainbow spectrum stroke -->
  <path d="M 38 77 C 26.8 77 19.5 69.5 19.5 59.3 C 19.5 50.4 25.5 43.4 33.6 41.7 C 36.6 29.0 48.2 20.5 61.6 20.5 C 76.5 20.5 88.8 30.8 90.8 44.6 C 100.3 45.7 107.8 53.5 107.8 62.8 C 107.8 71.2 100.8 77 91.5 77 Z"
        fill="#0a1224" fill-opacity="0.86"/>
  <g filter="url(#cloudGlow)">
    <path d="M 38 77 C 26.8 77 19.5 69.5 19.5 59.3 C 19.5 50.4 25.5 43.4 33.6 41.7 C 36.6 29.0 48.2 20.5 61.6 20.5 C 76.5 20.5 88.8 30.8 90.8 44.6 C 100.3 45.7 107.8 53.5 107.8 62.8 C 107.8 71.2 100.8 77 91.5 77"
          fill="none" stroke="url(#cloudArchGrad)" stroke-width="5.2" stroke-linejoin="round" stroke-linecap="round"/>
    <path d="M 38 77 L 91.5 77"
          fill="none" stroke="url(#cloudBaseGrad)" stroke-width="5.2" stroke-linecap="round"/>
  </g>

  <!-- Topology links -->
  <g stroke="#7dd3fc" stroke-width="2.2" stroke-linecap="round" stroke-opacity="0.92">
    <line x1="63.5" y1="38" x2="43" y2="59"/>
    <line x1="63.5" y1="38" x2="84" y2="59"/>
    <line x1="43" y1="59" x2="84" y2="59" stroke="#38bdf8" stroke-dasharray="3.2,2.4"/>
  </g>

  <!-- Router node -->
  <g transform="translate(63.5,37)">
    <circle cx="0" cy="1.8" r="10.2" fill="#020617" fill-opacity="0.58"/>
    <circle cx="0" cy="0" r="10.2" fill="url(#routerGrad)" stroke="#bae6fd" stroke-width="1.3"/>
    <g fill="none" stroke="#ffffff" stroke-width="1.35" stroke-linecap="round" stroke-linejoin="round">
      <line x1="0" y1="-2.2" x2="0" y2="-6.5"/>
      <polyline points="-2.2,-4.5 0,-6.7 2.2,-4.5"/>
      <line x1="0" y1="2.2" x2="0" y2="6.5"/>
      <polyline points="-2.2,4.5 0,6.7 2.2,4.5"/>
      <line x1="-6.8" y1="0" x2="-2.2" y2="0"/>
      <polyline points="-4.0,-2.0 -2.0,0 -4.0,2.0"/>
      <line x1="6.8" y1="0" x2="2.2" y2="0"/>
      <polyline points="4.0,-2.0 2.0,0 4.0,2.0"/>
    </g>
  </g>

  <!-- Switch node -->
  <g transform="translate(43,59)">
    <rect x="-9" y="-6" width="18" height="14" rx="3.5" fill="#020617" fill-opacity="0.58"/>
    <rect x="-9" y="-7.5" width="18" height="14" rx="3.5" fill="url(#switchGrad)" stroke="#a7f3d0" stroke-width="1.2"/>
    <path d="M -5 -2.5 L 4.2 -2.5 M 2.1 -4.4 L 4.5 -2.5 L 2.1 -0.6 M 5 1.3 L -4.2 1.3 M -2.1 -0.6 L -4.5 1.3 L -2.1 3.2"
          fill="none" stroke="#ffffff" stroke-width="1.35" stroke-linecap="round" stroke-linejoin="round"/>
  </g>

  <!-- Linux / KVM terminal node -->
  <g transform="translate(84,59)">
    <rect x="-9.5" y="-6" width="19" height="14" rx="3.5" fill="#020617" fill-opacity="0.58"/>
    <rect x="-9.5" y="-7.5" width="19" height="14" rx="3.5" fill="#0f172a" stroke="#38bdf8" stroke-width="1.3"/>
    <path d="M -5.2 -3.5 L -1.2 -0.8 L -5.2 1.9 M 0.8 2.1 L 5.6 2.1"
          fill="none" stroke="#4ade80" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"/>
  </g>

  <!-- Bottom label badge -->
  <rect x="20" y="87.5" width="88" height="19.5" rx="9.75" fill="#070d1a" stroke="#334155" stroke-width="1.2"/>
  <circle cx="30.5" cy="97.25" r="2.6" fill="#22c55e"/>
  <text x="38" y="100.8" font-family="Cantarell, Noto Sans, DejaVu Sans, sans-serif" font-weight="800" font-size="10.2" letter-spacing="0.6" fill="#f8fafc">HCL</text>
  <text x="64" y="100.8" font-family="Cantarell, Noto Sans, DejaVu Sans, sans-serif" font-weight="700" font-size="10.2" letter-spacing="0.4" fill="#38bdf8">Linux</text>
</svg>
"""


def _render_svg_to_png(svg_path: Path, png_path: Path, size: int) -> bool:
    """Rasterize `svg_path` to `size`x`size` PNG via librsvg + PyCairo if installed."""
    try:
        import cairo
        import gi

        gi.require_version("Rsvg", "2.0")
        from gi.repository import Rsvg

        handle = Rsvg.Handle.new_from_file(str(svg_path))
        surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, size, size)
        ctx = cairo.Context(surf)
        ctx.scale(size / 128.0, size / 128.0)
        vp = Rsvg.Rectangle()
        vp.x, vp.y, vp.width, vp.height = 0.0, 0.0, 128.0, 128.0
        handle.render_document(ctx, vp)
        png_path.parent.mkdir(parents=True, exist_ok=True)
        surf.write_to_png(str(png_path))
        return True
    except Exception:
        return False


def hicolor_root(paths: AssetPaths) -> Path:
    """Return workspace hicolor icon theme root."""
    return paths.icons_dir / "hicolor"


def ensure_app_icons(paths: AssetPaths) -> tuple[Path, list[Path]]:
    """Materialize SVG + hicolor multi-size PNG icons under workspace/assets/icons/."""
    theme_root = hicolor_root(paths)
    svg_hicolor = theme_root / "scalable" / "apps" / f"{APP_ID}.svg"
    svg_hicolor.parent.mkdir(parents=True, exist_ok=True)
    svg_changed = not svg_hicolor.exists() or svg_hicolor.read_text(encoding="utf-8") != HCL_LINUX_ICON_SVG
    if svg_changed:
        svg_hicolor.write_text(HCL_LINUX_ICON_SVG, encoding="utf-8")

    # Also expose convenient top-level SVG/PNG paths inside assets/icons/
    svg_alias = paths.icons_dir / "hcl-linux.svg"
    svg_alias.parent.mkdir(parents=True, exist_ok=True)
    if not svg_alias.exists() or svg_alias.read_text(encoding="utf-8") != HCL_LINUX_ICON_SVG:
        svg_alias.write_text(HCL_LINUX_ICON_SVG, encoding="utf-8")

    # Minimal hicolor index.theme so GTK4 IconTheme resolves cleanly from custom search path
    index_theme = theme_root / "index.theme"
    if not index_theme.exists():
        dirs = ",".join(["scalable/apps", *(f"{s}x{s}/apps" for s in PNG_ICON_SIZES)])
        lines = [
            "[Icon Theme]",
            "Name=Hicolor",
            f"Directories={dirs}",
            "",
            "[scalable/apps]",
            "Size=128",
            "MinSize=16",
            "MaxSize=512",
            "Context=Applications",
            "Type=Scalable",
            "",
        ]
        for sz in PNG_ICON_SIZES:
            lines.extend([f"[{sz}x{sz}/apps]", f"Size={sz}", "Context=Applications", "Type=Fixed", ""])
        index_theme.write_text("\n".join(lines), encoding="utf-8")

    pngs: list[Path] = []
    for sz in PNG_ICON_SIZES:
        png_path = theme_root / f"{sz}x{sz}" / "apps" / f"{APP_ID}.png"
        if svg_changed or not png_path.exists():
            _render_svg_to_png(svg_hicolor, png_path, sz)
        if png_path.exists():
            pngs.append(png_path)

    png_256 = theme_root / "256x256" / "apps" / f"{APP_ID}.png"
    png_alias = paths.icons_dir / "hcl-linux.png"
    if png_256.exists() and (not png_alias.exists() or png_alias.stat().st_mtime < png_256.stat().st_mtime):
        shutil.copy2(png_256, png_alias)

    return svg_hicolor, pngs


def build_desktop_entry(paths: AssetPaths, icon_value: str = APP_ID) -> str:
    """Render a FreeDesktop .desktop launcher specification."""
    hcl_bin = paths.workspace / "hcl"
    return "\n".join(
        [
            "[Desktop Entry]",
            "Version=1.0",
            "Type=Application",
            "Name=HCL Linux",
            "Name[zh_CN]=HCL Linux 网络模拟器",
            "GenericName=H3C Cloud Lab Emulator",
            "GenericName[zh_CN]=华三云实验室原生仿真平台",
            "Comment=Native Linux QEMU/KVM workbench for H3C Comware V7 labs",
            "Comment[zh_CN]=基于 QEMU/KVM 的 H3C Comware V7 原生 Linux 实验台",
            f'Exec="{hcl_bin}" gui %f',
            f"Path={paths.workspace}",
            f"Icon={icon_value}",
            "Terminal=false",
            "Categories=Network;",
            "Keywords=HCL;H3C;Comware;QEMU;KVM;Network;",
            f"StartupWMClass={APP_ID}",
            "StartupNotify=true",
            "",
        ]
    )


def _default_data_home() -> Path:
    xdg = os.environ.get("XDG_DATA_HOME", "").strip()
    return Path(xdg) if xdg else Path.home() / ".local" / "share"


def install_desktop_integration(paths: AssetPaths, data_home: Path | None = None) -> tuple[Path, list[Path]]:
    """Install hicolor icons and .desktop launcher into XDG data home."""
    target_home = (data_home or _default_data_home()).expanduser().resolve()
    svg_src, png_srcs = ensure_app_icons(paths)

    installed_icons: list[Path] = []
    dst_svg = target_home / "icons" / "hicolor" / "scalable" / "apps" / f"{APP_ID}.svg"
    dst_svg.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(svg_src, dst_svg)
    installed_icons.append(dst_svg)

    for png_src in png_srcs:
        size_dir = png_src.parent.parent.name
        dst_png = target_home / "icons" / "hicolor" / size_dir / "apps" / png_src.name
        dst_png.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(png_src, dst_png)
        installed_icons.append(dst_png)

    desktop_path = target_home / "applications" / f"{APP_ID}.desktop"
    desktop_path.parent.mkdir(parents=True, exist_ok=True)
    desktop_path.write_text(build_desktop_entry(paths, icon_value=APP_ID), encoding="utf-8")
    desktop_path.chmod(0o755)

    for cmd in (
        ["gtk-update-icon-cache", "-f", "-t", str(target_home / "icons" / "hicolor")],
        ["update-desktop-database", str(target_home / "applications")],
    ):
        exe = shutil.which(cmd[0])
        if exe:
            subprocess.run([exe, *cmd[1:]], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    return desktop_path, installed_icons


def uninstall_desktop_integration(data_home: Path | None = None) -> list[Path]:
    """Remove installed .desktop entry and hicolor icons from XDG data home."""
    target_home = (data_home or _default_data_home()).expanduser().resolve()
    removed: list[Path] = []
    candidates = [
        target_home / "applications" / f"{APP_ID}.desktop",
        target_home / "icons" / "hicolor" / "scalable" / "apps" / f"{APP_ID}.svg",
        *(target_home / "icons" / "hicolor" / f"{s}x{s}" / "apps" / f"{APP_ID}.png" for s in PNG_ICON_SIZES),
    ]
    for p in candidates:
        if p.exists():
            p.unlink()
            removed.append(p)
    return removed
