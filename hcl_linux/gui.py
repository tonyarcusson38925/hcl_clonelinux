"""GTK4 + librsvg + Vte3 visual topology workbench for HCL Linux."""

import math
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import sys
import threading
import time
from typing import Any, Callable

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Rsvg", "2.0")
gi.require_version("Vte", "3.91")

from gi.repository import Gdk, Gio, GLib, Gtk, Pango, Rsvg, Vte  # noqa: E402

from hcl_linux.app_icon import APP_ID, ensure_app_icons
from hcl_linux.assets import initialize_assets
from hcl_linux.config import AssetPaths
from hcl_linux.i18n import load_lang_preference, normalize_lang, save_lang_preference, tr, tr_category, tr_model_desc
from hcl_linux.models import DEVICE_MODELS, DeviceModel, get_model
from hcl_linux.topology import InterfaceResolver, LinkSpec, NodeSpec, Topology
from hcl_linux.vm import LabRuntime, SerialConsoleHub


NODE_SIZE = 56.0
GRID_STEP = 32.0


def _distance_to_segment(px: float, py: float, x1: float, y1: float, x2: float, y2: float) -> float:
    dx, dy = x2 - x1, y2 - y1
    seg_len_sq = dx * dx + dy * dy
    if seg_len_sq == 0:
        return math.hypot(px - x1, py - y1)
    t = max(0.0, min(1.0, ((px - x1) * dx + (py - y1) * dy) / seg_len_sq))
    return math.hypot(px - (x1 + t * dx), py - (y1 + t * dy))


class TopologyCanvas(Gtk.DrawingArea):
    """Interactive vector topology canvas supporting drag, zoom/pan, cabling, and menus."""

    def __init__(self, app_win: "HclMainWindow") -> None:
        super().__init__()
        self.win = app_win
        self.set_hexpand(True)
        self.set_vexpand(True)
        self.set_focusable(True)
        self.set_draw_func(self._on_draw)

        self.zoom = 1.0
        self.pan_x = 0.0
        self.pan_y = 0.0
        self.mode = "select"  # "select" | "link"
        self.selected_node: str | None = None
        self.selected_link: str | None = None
        self.pending_link_src: tuple[str, int, str] | None = None
        self.hover_world: tuple[float, float] = (0.0, 0.0)

        self._drag_node: str | None = None
        self._drag_start_world: tuple[float, float] = (0.0, 0.0)
        self._drag_orig_pos: tuple[float, float] = (0.0, 0.0)
        self._panning = False
        self._pan_orig: tuple[float, float] = (0.0, 0.0)
        self._svg_cache: dict[str, Rsvg.Handle] = {}

        self._setup_controllers()

    def _setup_controllers(self) -> None:
        click = Gtk.GestureClick.new()
        click.set_button(0)
        click.connect("pressed", self._on_click_pressed)
        self.add_controller(click)

        drag = Gtk.GestureDrag.new()
        drag.set_button(0)
        drag.connect("drag-begin", self._on_drag_begin)
        drag.connect("drag-update", self._on_drag_update)
        drag.connect("drag-end", self._on_drag_end)
        self.add_controller(drag)

        motion = Gtk.EventControllerMotion.new()
        motion.connect("motion", self._on_motion)
        self.add_controller(motion)

        scroll = Gtk.EventControllerScroll.new(Gtk.EventControllerScrollFlags.VERTICAL)
        scroll.connect("scroll", self._on_scroll)
        self.add_controller(scroll)

        drop = Gtk.DropTarget.new(str, Gdk.DragAction.COPY)
        drop.connect("drop", self._on_drop)
        self.add_controller(drop)

    def _to_world(self, sx: float, sy: float) -> tuple[float, float]:
        return (sx - self.pan_x) / self.zoom, (sy - self.pan_y) / self.zoom

    def _get_svg(self, model: DeviceModel, running: bool, selected: bool) -> Rsvg.Handle | None:
        variant = "onSelect" if (running and selected) else ("on" if running else "normal")
        rel = f"workspace/{variant}/{model.icon_name}.svg"
        if rel not in self._svg_cache:
            path = self.win.paths.icons_dir / rel
            if not path.exists():
                path = self.win.paths.icons_dir / "workspace" / "normal" / f"{model.icon_name}.svg"
            if not path.exists():
                path = self.win.paths.icons_dir / "workspace" / "normal" / "router.svg"
            if not path.exists():
                return None
            try:
                self._svg_cache[rel] = Rsvg.Handle.new_from_file(str(path))
            except Exception:
                return None
        return self._svg_cache[rel]

    def _hit_node(self, wx: float, wy: float) -> NodeSpec | None:
        half = NODE_SIZE / 2.0 + 6.0
        for node in reversed(self.win.topology.nodes):
            if abs(wx - node.x) <= half and abs(wy - node.y) <= half:
                return node
        return None

    def _link_endpoints(self, lk: LinkSpec, sibling_idx: int, sibling_count: int) -> tuple[float, float, float, float]:
        n1 = self.win.topology.get_node(lk.a_node)
        n2 = self.win.topology.get_node(lk.b_node)
        x1, y1, x2, y2 = n1.x, n1.y, n2.x, n2.y
        if sibling_count > 1:
            dx, dy = x2 - x1, y2 - y1
            dist = math.hypot(dx, dy) or 1.0
            nx, ny = -dy / dist, dx / dist
            shift = (sibling_idx - (sibling_count - 1) / 2.0) * 14.0
            x1 += nx * shift
            y1 += ny * shift
            x2 += nx * shift
            y2 += ny * shift
        return x1, y1, x2, y2

    def _grouped_links(self) -> list[tuple[LinkSpec, int, int]]:
        groups: dict[tuple[str, str], list[LinkSpec]] = {}
        for lk in self.win.topology.links:
            key = tuple(sorted((lk.a_node, lk.b_node)))
            groups.setdefault((key[0], key[1]), []).append(lk)
        out: list[tuple[LinkSpec, int, int]] = []
        for lk in self.win.topology.links:
            key = tuple(sorted((lk.a_node, lk.b_node)))
            grp = groups[(key[0], key[1])]
            out.append((lk, grp.index(lk), len(grp)))
        return out

    def _hit_link(self, wx: float, wy: float) -> LinkSpec | None:
        for lk, idx, cnt in self._grouped_links():
            x1, y1, x2, y2 = self._link_endpoints(lk, idx, cnt)
            if _distance_to_segment(wx, wy, x1, y1, x2, y2) <= 9.0:
                return lk
        return None

    def _on_draw(self, _area: Gtk.DrawingArea, cr, width: int, height: int) -> None:
        # Engineering background
        cr.set_source_rgb(0.965, 0.976, 0.992)
        cr.rectangle(0, 0, width, height)
        cr.fill()

        cr.save()
        cr.translate(self.pan_x, self.pan_y)
        cr.scale(self.zoom, self.zoom)

        # Subtle dot grid across visible world bounds
        x0, y0 = self._to_world(0, 0)
        x1, y1 = self._to_world(width, height)
        gx_start = math.floor(x0 / GRID_STEP) * GRID_STEP
        gy_start = math.floor(y0 / GRID_STEP) * GRID_STEP
        cr.set_source_rgba(0.55, 0.64, 0.76, 0.35)
        gx = gx_start
        while gx <= x1:
            gy = gy_start
            while gy <= y1:
                cr.arc(gx, gy, 1.1, 0, 2 * math.pi)
                cr.fill()
                gy += GRID_STEP
            gx += GRID_STEP

        active_caps = {(n, ifno) for n, ifno, _, _ in self.win.runtime.fabric.active_captures()}

        # Draw cables
        for lk, idx, cnt in self._grouped_links():
            px1, py1, px2, py2 = self._link_endpoints(lk, idx, cnt)
            a_run = self.win.runtime.is_running(lk.a_node)
            b_run = self.win.runtime.is_running(lk.b_node)
            both_up = lk.up and a_run and b_run
            selected = lk.id == self.selected_link

            if selected:
                cr.set_source_rgb(0.15, 0.45, 0.95)
                cr.set_line_width(3.4)
            elif both_up:
                cr.set_source_rgb(0.16, 0.60, 0.35)
                cr.set_line_width(2.2)
            else:
                cr.set_source_rgb(0.35, 0.41, 0.50)
                cr.set_line_width(2.0)

            cr.move_to(px1, py1)
            cr.line_to(px2, py2)
            cr.stroke()

            dx, dy = px2 - px1, py2 - py1
            dist = math.hypot(dx, dy) or 1.0
            ux, uy = dx / dist, dy / dist

            # Endpoint link-state LEDs and labels outside node icons
            for end_node, end_if, ex, ey, dir_sign in (
                (lk.a_node, lk.a_ifno, px1 + ux * 38.0, py1 + uy * 38.0, 1),
                (lk.b_node, lk.b_ifno, px2 - ux * 38.0, py2 - uy * 38.0, -1),
            ):
                up = lk.up and self.win.runtime.is_running(end_node)
                cr.set_source_rgb(0.12, 0.72, 0.32) if up else cr.set_source_rgb(0.86, 0.22, 0.22)
                cr.arc(ex, ey, 4.2, 0, 2 * math.pi)
                cr.fill()
                if (end_node, end_if) in active_caps:
                    cr.set_source_rgb(0.95, 0.65, 0.05)
                    cr.arc(ex, ey, 7.0, 0, 2 * math.pi)
                    cr.set_line_width(1.6)
                    cr.stroke()

                label = self.win.if_short_label(end_node, end_if)
                if (end_node, end_if) in active_caps:
                    label = self.win.tr("canvas.cap_tag", label=label)
                lx = px1 + ux * 52.0 if dir_sign == 1 else px2 - ux * 52.0
                ly = (py1 + uy * 52.0 if dir_sign == 1 else py2 - uy * 52.0) - 6.0
                self._draw_tag(cr, lx, ly, label, font_size=9.5, fg=(0.20, 0.27, 0.36), bg=(1.0, 1.0, 1.0, 0.85))

        # Pending rubber-band cable during link creation
        if self.pending_link_src is not None and self.win.topology.has_node(self.pending_link_src[0]):
            src_node = self.win.topology.get_node(self.pending_link_src[0])
            cr.set_source_rgb(0.15, 0.45, 0.95)
            cr.set_line_width(2.0)
            cr.set_dash([6.0, 4.0])
            cr.move_to(src_node.x, src_node.y)
            cr.line_to(self.hover_world[0], self.hover_world[1])
            cr.stroke()
            cr.set_dash([])

        # Draw nodes
        for node in self.win.topology.nodes:
            model = get_model(node.model)
            running = self.win.runtime.is_running(node.name)
            selected = node.name == self.selected_node
            half = NODE_SIZE / 2.0

            if selected:
                cr.set_source_rgba(0.15, 0.45, 0.95, 0.14)
                cr.rectangle(node.x - half - 6, node.y - half - 6, NODE_SIZE + 12, NODE_SIZE + 12)
                cr.fill()
                cr.set_source_rgb(0.15, 0.45, 0.95)
                cr.set_line_width(1.8)
                cr.rectangle(node.x - half - 6, node.y - half - 6, NODE_SIZE + 12, NODE_SIZE + 12)
                cr.stroke()

            handle = self._get_svg(model, running, selected)
            if handle is not None:
                vp = Rsvg.Rectangle()
                vp.x = node.x - half
                vp.y = node.y - half
                vp.width = NODE_SIZE
                vp.height = NODE_SIZE
                handle.render_document(cr, vp)
            else:
                cr.set_source_rgb(0.24, 0.36, 0.56)
                cr.rectangle(node.x - half, node.y - half, NODE_SIZE, NODE_SIZE)
                cr.fill()

            # Status dot
            cr.set_source_rgb(0.12, 0.72, 0.32) if running else cr.set_source_rgb(0.58, 0.64, 0.72)
            cr.arc(node.x + half - 2, node.y - half + 2, 5.2, 0, 2 * math.pi)
            cr.fill()
            cr.set_source_rgb(1, 1, 1)
            cr.set_line_width(1.3)
            cr.arc(node.x + half - 2, node.y - half + 2, 5.2, 0, 2 * math.pi)
            cr.stroke()

            self._draw_tag(cr, node.x, node.y + half + 13, node.name, font_size=11.0, bold=True, fg=(0.10, 0.14, 0.22))
            self._draw_tag(cr, node.x, node.y + half + 26, model.display_name, font_size=8.8, fg=(0.40, 0.47, 0.56))

        cr.restore()

    def _draw_tag(
        self,
        cr,
        cx: float,
        cy: float,
        text: str,
        font_size: float = 10.0,
        bold: bool = False,
        fg: tuple[float, float, float] = (0.1, 0.1, 0.1),
        bg: tuple[float, float, float, float] | None = None,
    ) -> None:
        cr.select_font_face("Sans", 0, 1 if bold else 0)
        cr.set_font_size(font_size)
        ext = cr.text_extents(text)
        tx = cx - ext.width / 2.0 - ext.x_bearing
        ty = cy - ext.height / 2.0 - ext.y_bearing
        if bg is not None:
            cr.set_source_rgba(*bg)
            cr.rectangle(cx - ext.width / 2.0 - 3, cy - ext.height / 2.0 - 2, ext.width + 6, ext.height + 4)
            cr.fill()
        cr.set_source_rgb(*fg)
        cr.move_to(tx, ty)
        cr.show_text(text)

    def _on_click_pressed(self, gesture: Gtk.GestureClick, n_press: int, x: float, y: float) -> None:
        self.grab_focus()
        btn = gesture.get_current_button()
        wx, wy = self._to_world(x, y)
        node = self._hit_node(wx, wy)
        link = None if node else self._hit_link(wx, wy)

        if btn == 3:
            if node is not None:
                self.selected_node = node.name
                self.selected_link = None
                self.queue_draw()
                self.win.show_node_context_menu(self, x, y, node.name)
            elif link is not None:
                self.selected_link = link.id
                self.selected_node = None
                self.queue_draw()
                self.win.show_link_context_menu(self, x, y, link)
            return

        if btn != 1:
            return

        if self.mode == "link":
            if node is not None:
                self.win.handle_link_click(self, x, y, node)
            else:
                self.pending_link_src = None
            self.queue_draw()
            return

        self.selected_node = node.name if node else None
        self.selected_link = link.id if link else None
        self.queue_draw()
        if node is not None and n_press == 2:
            self.win.open_console_for_node(node.name, auto_start=True)

    def _on_drag_begin(self, gesture: Gtk.GestureDrag, start_x: float, start_y: float) -> None:
        btn = gesture.get_current_button()
        wx, wy = self._to_world(start_x, start_y)
        node = self._hit_node(wx, wy) if (btn == 1 and self.mode == "select") else None
        if node is not None:
            self._drag_node = node.name
            self._drag_start_world = (wx, wy)
            self._drag_orig_pos = (node.x, node.y)
        elif btn in (2, 1) and node is None and self.mode == "select":
            self._panning = True
            self._pan_orig = (self.pan_x, self.pan_y)

    def _on_drag_update(self, _gesture: Gtk.GestureDrag, offset_x: float, offset_y: float) -> None:
        if self._drag_node is not None and self.win.topology.has_node(self._drag_node):
            node = self.win.topology.get_node(self._drag_node)
            node.x = self._drag_orig_pos[0] + offset_x / self.zoom
            node.y = self._drag_orig_pos[1] + offset_y / self.zoom
            self.queue_draw()
        elif self._panning:
            self.pan_x = self._pan_orig[0] + offset_x
            self.pan_y = self._pan_orig[1] + offset_y
            self.queue_draw()

    def _on_drag_end(self, _gesture: Gtk.GestureDrag, _offset_x: float, _offset_y: float) -> None:
        self._drag_node = None
        self._panning = False

    def _on_motion(self, _ctrl: Gtk.EventControllerMotion, x: float, y: float) -> None:
        self.hover_world = self._to_world(x, y)
        if self.pending_link_src is not None:
            self.queue_draw()

    def _on_scroll(self, _ctrl: Gtk.EventControllerScroll, _dx: float, dy: float) -> bool:
        factor = 1.1 if dy < 0 else (1.0 / 1.1)
        new_zoom = max(0.4, min(2.4, self.zoom * factor))
        self.zoom = new_zoom
        self.queue_draw()
        return True

    def _on_drop(self, _target: Gtk.DropTarget, value: str, x: float, y: float) -> bool:
        wx, wy = self._to_world(x, y)
        self.win.add_device_at(value, wx, wy)
        return True


class ConsoleTabWidget(Gtk.Box):
    """Embedded GPU-accelerated VTE serial console tab bound to one SerialConsoleHub."""

    def __init__(self, node_name: str, win: "HclMainWindow") -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        self.node_name = node_name
        self.win = win
        self._hub: SerialConsoleHub | None = None
        self._sub_cb: Callable[[bytes], None] | None = None
        self._connected_port: int | None = None

        bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        bar.set_margin_start(6)
        bar.set_margin_end(6)
        bar.set_margin_top(4)

        self.status_lbl = Gtk.Label(label=self.win.tr("con.connecting", node=node_name))
        self.status_lbl.set_hexpand(True)
        self.status_lbl.set_halign(Gtk.Align.START)
        bar.append(self.status_lbl)

        self._enter_btn = Gtk.Button(label=self.win.tr("con.enter"))
        self._enter_btn.connect("clicked", lambda _b: self.send_raw(b"\r\n"))
        bar.append(self._enter_btn)

        for lbl_key, payload in (("con.ctrl_c", b"\x03"), ("con.ctrl_z", b"\x1a")):
            btn = Gtk.Button(label=self.win.tr(lbl_key))
            btn.connect("clicked", lambda _b, p=payload: self.send_raw(p))
            bar.append(btn)

        self._ext_btn = Gtk.Button(label=self.win.tr("con.pop_out"))
        self._ext_btn.connect("clicked", lambda _b: self.win.open_external_terminal(self.node_name))
        bar.append(self._ext_btn)
        self.append(bar)

        self.term = Vte.Terminal.new()
        self.term.set_hexpand(True)
        self.term.set_vexpand(True)
        self.term.set_scrollback_lines(4000)
        font_desc = Pango.FontDescription.from_string("Monospace 11")
        self.term.set_font(font_desc)
        fg = Gdk.RGBA()
        fg.parse("#E2E8F0")
        bg = Gdk.RGBA()
        bg.parse("#0F172A")
        self.term.set_colors(fg, bg, None)
        self.term.connect("commit", self._on_commit)

        scroll = Gtk.ScrolledWindow()
        scroll.set_child(self.term)
        scroll.set_hexpand(True)
        scroll.set_vexpand(True)
        self.append(scroll)

    def attach(self, hub: SerialConsoleHub) -> None:
        """Bind VTE widget to a running SerialConsoleHub."""
        self.detach()
        self._hub = hub

        def on_chunk(data: bytes) -> None:
            GLib.idle_add(self._feed_idle, data)

        self._sub_cb = on_chunk
        hub.subscribe(on_chunk, replay=True)
        self._connected_port = hub.qemu_port
        self.retranslate()

    def retranslate(self) -> None:
        """Refresh console widget labels in active UI language."""
        self._enter_btn.set_label(self.win.tr("con.enter"))
        self._ext_btn.set_label(self.win.tr("con.pop_out"))
        if self._connected_port is not None:
            self.status_lbl.set_text(self.win.tr("con.connected", node=self.node_name, port=self._connected_port))
        else:
            self.status_lbl.set_text(self.win.tr("con.connecting", node=self.node_name))

    def _feed_idle(self, data: bytes) -> bool:
        self.term.feed(data)
        return GLib.SOURCE_REMOVE

    def detach(self) -> None:
        """Unsubscribe from current SerialConsoleHub."""
        self._connected_port = None
        if self._hub is not None and self._sub_cb is not None:
            self._hub.unsubscribe(self._sub_cb)
        self._hub = None
        self._sub_cb = None

    def send_raw(self, data: bytes) -> None:
        """Send raw control bytes to the attached serial hub."""
        if self._hub is not None:
            self._hub.send_bytes(data)
            self.term.grab_focus()

    def _on_commit(self, _term: Vte.Terminal, text: str, _length: int) -> None:
        if self._hub is not None:
            self._hub.send_bytes(text.encode("utf-8", "replace"))


class HclMainWindow(Gtk.ApplicationWindow):
    """Main HCL Linux desktop workbench window."""

    def __init__(self, app: Gtk.Application, paths: AssetPaths, topo_path: Path | None = None, lang: str | None = None) -> None:
        self.paths = paths
        self.lang = load_lang_preference(paths, cli_lang=lang)
        super().__init__(application=app, title=tr("app.title", self.lang))
        self.set_default_size(1360, 860)
        ensure_app_icons(paths)
        disp = self.get_display() or Gdk.Display.get_default()
        if disp is not None:
            theme = Gtk.IconTheme.get_for_display(disp)
            icon_search = str(paths.icons_dir)
            if icon_search not in (theme.get_search_path() or []):
                theme.add_search_path(icon_search)
        Gtk.Window.set_default_icon_name(APP_ID)
        self.set_icon_name(APP_ID)
        self.topo_path = topo_path
        self.topology = Topology.load(topo_path) if (topo_path and topo_path.exists()) else Topology(name="untitled")
        self.runtime = self._make_runtime()
        self._console_tabs: dict[str, ConsoleTabWidget] = {}
        self._hdr_buttons: dict[str, Gtk.Button] = {}
        self._zoom_buttons: list[tuple[str, Gtk.Button]] = []
        self._palette_cat_labels: list[tuple[str, Gtk.Label]] = []
        self._palette_model_widgets: list[tuple[DeviceModel, Gtk.Button, Gtk.Label | None]] = []
        self._hint_state: tuple[str, dict[str, Any]] = ("hint.ready", {})
        self._updating_lang = False

        self._build_ui()
        self._update_title()
        self.connect("close-request", self._on_close_request)
        GLib.timeout_add(800, self._periodic_refresh)
        self.log_event(self.tr("log.init"))

    def tr(self, key: str, **kwargs: Any) -> str:
        """Translate UI string using active window language."""
        return tr(key, lang=self.lang, **kwargs)

    def _set_hint(self, key: str, **kwargs: Any) -> None:
        self._hint_state = (key, kwargs)
        self.mode_hint_lbl.set_text(self.tr(key, **kwargs))

    def _update_title(self) -> None:
        if self.topo_path is not None:
            self.set_title(self.tr("app.title.file", name=self.topology.name, file=self.topo_path.name))
        elif self.topology.name and self.topology.name != "untitled":
            self.set_title(self.tr("app.title.file", name=self.topology.name, file=f"{self.topology.name}.hcl.json"))
        else:
            self.set_title(self.tr("app.title"))

    def set_language(self, lang: str, persist: bool = True) -> None:
        """Switch UI language live without disrupting running VMs or open console tabs."""
        norm = normalize_lang(lang) or "en"
        if norm == self.lang and not persist:
            return
        self.lang = norm
        if persist:
            save_lang_preference(self.paths, norm)
        self._apply_language()

    def _on_lang_selected(self, dd: Gtk.DropDown, _pspec: Any) -> None:
        if self._updating_lang:
            return
        idx = dd.get_selected()
        self.set_language("zh" if idx == 0 else "en", persist=True)

    def _apply_language(self) -> None:
        self._updating_lang = True
        try:
            self.lang_dd.set_selected(0 if self.lang == "zh" else 1)
        finally:
            self._updating_lang = False

        self.lang_dd.set_tooltip_text(self.tr("hdr.lang_tip"))
        self._update_title()
        for key, btn in self._hdr_buttons.items():
            btn.set_label(self.tr(key))

        self.btn_mode_select.set_label(self.tr("tb.select"))
        self.btn_mode_link.set_label(self.tr("tb.link"))
        for key, zb in self._zoom_buttons:
            zb.set_label(self.tr(key))
        self.mode_hint_lbl.set_text(self.tr(self._hint_state[0], **self._hint_state[1]))

        for cat, lbl in self._palette_cat_labels:
            lbl.set_markup(f"<b>{tr_category(cat, self.lang)}</b>")
        for model, btn, sub_lbl in self._palette_model_widgets:
            btn.set_tooltip_text(tr_model_desc(model.key, model.description, self.lang))
            if sub_lbl is not None and not model.ram_mb:
                sub_lbl.set_markup(f"<small>{self.tr('palette.virtual_l2')}</small>")

        self.events_tab_lbl.set_text(self.tr("dock.events"))
        self._refresh_capture_label()
        for tab in self._console_tabs.values():
            tab.retranslate()
        self.canvas.queue_draw()

    def _project_dir(self) -> Path:
        base = self.topo_path.stem.replace(".hcl", "") if self.topo_path else self.topology.name
        return self.paths.projects_dir / (base or "untitled")

    def _make_runtime(self) -> LabRuntime:
        return LabRuntime(
            self.paths,
            self.topology,
            self._project_dir(),
            on_event=lambda msg: GLib.idle_add(self._append_log_idle, msg),
        )

    def _build_ui(self) -> None:
        header = Gtk.HeaderBar()
        self.set_titlebar(header)

        brand_icon = Gtk.Image.new_from_icon_name(APP_ID)
        brand_icon.set_pixel_size(24)
        header.pack_start(brand_icon)

        for key, cb in (
            ("hdr.new", lambda _b: self._action_new()),
            ("hdr.open", lambda _b: self._action_open()),
            ("hdr.save", lambda _b: self._action_save()),
            ("hdr.save_as", lambda _b: self._action_save_as()),
        ):
            btn = Gtk.Button(label=self.tr(key))
            btn.connect("clicked", cb)
            header.pack_start(btn)
            self._hdr_buttons[key] = btn

        self.lang_dd = Gtk.DropDown.new_from_strings(["简体中文", "English"])
        self.lang_dd.set_selected(0 if self.lang == "zh" else 1)
        self.lang_dd.set_tooltip_text(self.tr("hdr.lang_tip"))
        self.lang_dd.connect("notify::selected", self._on_lang_selected)
        header.pack_end(self.lang_dd)

        start_all_btn = Gtk.Button(label=self.tr("hdr.start_all"))
        start_all_btn.add_css_class("suggested-action")
        start_all_btn.connect("clicked", lambda _b: self._start_all_async())
        header.pack_end(start_all_btn)
        self._hdr_buttons["hdr.start_all"] = start_all_btn

        stop_all_btn = Gtk.Button(label=self.tr("hdr.stop_all"))
        stop_all_btn.add_css_class("destructive-action")
        stop_all_btn.connect("clicked", lambda _b: self._stop_all_async())
        header.pack_end(stop_all_btn)
        self._hdr_buttons["hdr.stop_all"] = stop_all_btn

        root_vbox = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        self.set_child(root_vbox)

        # Tool ribbon
        toolbar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        toolbar.set_margin_start(8)
        toolbar.set_margin_end(8)
        toolbar.set_margin_top(6)
        toolbar.set_margin_bottom(6)

        self.btn_mode_select = Gtk.ToggleButton(label=self.tr("tb.select"))
        self.btn_mode_select.set_active(True)
        self.btn_mode_link = Gtk.ToggleButton(label=self.tr("tb.link"))
        self.btn_mode_link.set_group(self.btn_mode_select)
        self.btn_mode_select.connect("toggled", self._on_mode_toggled)
        self.btn_mode_link.connect("toggled", self._on_mode_toggled)
        toolbar.append(self.btn_mode_select)
        toolbar.append(self.btn_mode_link)

        for key, delta in (("tb.zoom_out", -0.15), ("tb.zoom_reset", 0.0), ("tb.zoom_in", 0.15)):
            zb = Gtk.Button(label=self.tr(key))
            zb.connect("clicked", lambda _b, d=delta: self._zoom_canvas(d))
            toolbar.append(zb)
            self._zoom_buttons.append((key, zb))

        self.mode_hint_lbl = Gtk.Label(label=self.tr("hint.ready"))
        self.mode_hint_lbl.set_hexpand(True)
        self.mode_hint_lbl.set_halign(Gtk.Align.END)
        toolbar.append(self.mode_hint_lbl)
        root_vbox.append(toolbar)

        # Horizontal split: Palette | (Canvas / Console Dock)
        h_paned = Gtk.Paned(orientation=Gtk.Orientation.HORIZONTAL)
        h_paned.set_position(240)
        h_paned.set_hexpand(True)
        h_paned.set_vexpand(True)
        root_vbox.append(h_paned)

        h_paned.set_start_child(self._build_palette())

        v_paned = Gtk.Paned(orientation=Gtk.Orientation.VERTICAL)
        v_paned.set_position(520)
        v_paned.set_hexpand(True)
        v_paned.set_vexpand(True)
        h_paned.set_end_child(v_paned)

        self.canvas = TopologyCanvas(self)
        v_paned.set_start_child(self.canvas)

        self.dock_tabs = Gtk.Notebook()
        self.dock_tabs.set_scrollable(True)
        v_paned.set_end_child(self.dock_tabs)

        # Events & Captures tab
        ev_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        ev_scroll = Gtk.ScrolledWindow()
        ev_scroll.set_hexpand(True)
        ev_scroll.set_vexpand(True)
        self.log_view = Gtk.TextView()
        self.log_view.set_editable(False)
        self.log_view.set_monospace(True)
        ev_scroll.set_child(self.log_view)
        ev_box.append(ev_scroll)

        self.capture_lbl = Gtk.Label(label=self.tr("cap.none"))
        self.capture_lbl.set_halign(Gtk.Align.START)
        self.capture_lbl.set_margin_start(8)
        self.capture_lbl.set_margin_bottom(4)
        ev_box.append(self.capture_lbl)

        self.events_tab_lbl = Gtk.Label(label=self.tr("dock.events"))
        self.dock_tabs.append_page(ev_box, self.events_tab_lbl)

        key_ctrl = Gtk.EventControllerKey.new()
        key_ctrl.connect("key-pressed", self._on_window_key)
        self.add_controller(key_ctrl)

    def _build_palette(self) -> Gtk.Widget:
        scroll = Gtk.ScrolledWindow()
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        box.set_margin_start(8)
        box.set_margin_end(8)
        box.set_margin_top(8)
        box.set_margin_bottom(8)
        scroll.set_child(box)

        categories: list[str] = []
        for m in DEVICE_MODELS:
            if m.category not in categories:
                categories.append(m.category)

        for cat in categories:
            hdr = Gtk.Label(label=f"<b>{tr_category(cat, self.lang)}</b>")
            hdr.set_use_markup(True)
            hdr.set_halign(Gtk.Align.START)
            hdr.set_margin_top(6)
            box.append(hdr)
            self._palette_cat_labels.append((cat, hdr))

            for model in [m for m in DEVICE_MODELS if m.category == cat]:
                row = Gtk.Button()
                row_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
                icon_path = self.paths.icons_dir / "leftTools" / "device" / "dragSpecial" / f"{model.icon_name}.png"
                if icon_path.exists():
                    img = Gtk.Image.new_from_file(str(icon_path))
                    img.set_pixel_size(28)
                    row_box.append(img)
                txt_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=1)
                t_lbl = Gtk.Label(label=model.display_name)
                t_lbl.set_halign(Gtk.Align.START)
                sub = f"{model.ram_mb}M" if model.ram_mb else self.tr("palette.virtual_l2")
                s_lbl = Gtk.Label(label=f"<small>{sub}</small>")
                s_lbl.set_use_markup(True)
                s_lbl.set_halign(Gtk.Align.START)
                txt_box.append(t_lbl)
                txt_box.append(s_lbl)
                row_box.append(txt_box)
                row.set_child(row_box)
                row.set_tooltip_text(tr_model_desc(model.key, model.description, self.lang))
                row.connect("clicked", lambda _b, mk=model.key: self._add_device_auto(mk))

                ds = Gtk.DragSource.new()
                ds.set_actions(Gdk.DragAction.COPY)
                ds.connect("prepare", lambda _s, _x, _y, mk=model.key: Gdk.ContentProvider.new_for_value(mk))
                row.add_controller(ds)
                box.append(row)
                self._palette_model_widgets.append((model, row, s_lbl))

        return scroll

    def _on_mode_toggled(self, _btn: Gtk.ToggleButton) -> None:
        self.canvas.mode = "link" if self.btn_mode_link.get_active() else "select"
        self.canvas.pending_link_src = None
        if self.canvas.mode == "link":
            self._set_hint("hint.link_mode")
        else:
            self._set_hint("hint.ready")
        self.canvas.queue_draw()

    def _on_window_key(self, _ctrl: Gtk.EventControllerKey, keyval: int, _keycode: int, _state: Gdk.ModifierType) -> bool:
        if keyval == Gdk.KEY_Escape and self.canvas.mode == "link":
            self.canvas.pending_link_src = None
            self.btn_mode_select.set_active(True)
            return True
        if keyval == Gdk.KEY_Delete and self.canvas.has_focus():
            if self.canvas.selected_link:
                self._delete_link(self.canvas.selected_link)
                return True
            if self.canvas.selected_node:
                self._delete_node(self.canvas.selected_node)
                return True
        return False

    def _zoom_canvas(self, delta: float) -> None:
        self.canvas.zoom = 1.0 if delta == 0.0 else max(0.4, min(2.4, self.canvas.zoom + delta))
        self.canvas.queue_draw()

    def if_short_label(self, node_name: str, ifno: int) -> str:
        """Resolve concise interface label for canvas cable tags."""
        node = self.topology.get_node(node_name)
        for sp in self.runtime.resolver.list_interfaces(node.model):
            if sp.ifno == ifno:
                return sp.short_name
        return f"IF{ifno}"

    def _add_device_auto(self, model_key: str) -> None:
        n = len(self.topology.nodes)
        x = 140.0 + (n % 5) * 140.0
        y = 110.0 + (n // 5) * 130.0
        self.add_device_at(model_key, x, y)

    def add_device_at(self, model_key: str, x: float, y: float) -> NodeSpec:
        """Add device node to topology at `(x, y)` and redraw."""
        spec = self.topology.add_node(model_key, x=x, y=y)
        self.canvas.selected_node = spec.name
        self.canvas.queue_draw()
        self.log_event(self.tr("log.added", name=spec.name, model=spec.model))
        return spec

    def handle_link_click(self, parent: Gtk.Widget, sx: float, sy: float, node: NodeSpec) -> Gtk.Popover:
        """Show interface picker popover for Connect Link mode."""
        specs = self.runtime.resolver.list_interfaces(node.model)
        pop = Gtk.Popover()
        pop.set_parent(parent)
        pop.set_has_arrow(True)
        rect = Gdk.Rectangle()
        rect.x, rect.y, rect.width, rect.height = int(sx), int(sy), 1, 1
        pop.set_pointing_to(rect)

        outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        outer.set_margin_start(6)
        outer.set_margin_end(6)
        outer.set_margin_top(6)
        outer.set_margin_bottom(6)

        hdr = Gtk.Label(label=f"<b>{node.name} ({node.model})</b>")
        hdr.set_use_markup(True)
        hdr.set_halign(Gtk.Align.START)
        outer.append(hdr)

        scroll = Gtk.ScrolledWindow()
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroll.set_propagate_natural_width(True)
        scroll.set_propagate_natural_height(True)
        scroll.set_max_content_height(440)

        if len(specs) > 14:
            # Compact 3-column grid for high-port-count switches (e.g. 55-port S5820V2/S6850)
            scroll.set_min_content_width(380)
            grid = Gtk.Grid(row_spacing=4, column_spacing=4, column_homogeneous=True)
            cols = 3
            for idx, sp in enumerate(specs):
                busy = self.topology.is_port_busy(node.name, sp.ifno)
                lbl = self.tr("port.busy_short", short=sp.short_name) if busy else sp.short_name
                btn = Gtk.Button(label=lbl)
                state = self.tr("port.busy") if busy else self.tr("port.avail")
                btn.set_tooltip_text(self.tr("port.tip", name=sp.name, state=state))
                btn.set_sensitive(not busy)
                btn.connect("clicked", lambda _b, s=sp, p=pop: self._on_port_picked(node.name, s.ifno, s.short_name, p))
                grid.attach(btn, idx % cols, idx // cols, 1, 1)
            scroll.set_child(grid)
        else:
            scroll.set_min_content_width(270)
            vbox = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=3)
            for sp in specs:
                busy = self.topology.is_port_busy(node.name, sp.ifno)
                btn = Gtk.Button()
                row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
                left = Gtk.Label(label=f"<b>{sp.short_name}</b>")
                left.set_use_markup(True)
                left.set_halign(Gtk.Align.START)
                right = Gtk.Label(label=self.tr("port.busy") if busy else sp.name)
                right.set_halign(Gtk.Align.END)
                right.set_hexpand(True)
                right.add_css_class("dim-label")
                row.append(left)
                row.append(right)
                btn.set_child(row)
                btn.set_sensitive(not busy)
                btn.connect("clicked", lambda _b, s=sp, p=pop: self._on_port_picked(node.name, s.ifno, s.short_name, p))
                vbox.append(btn)
            scroll.set_child(vbox)

        outer.append(scroll)
        pop.set_child(outer)
        pop.popup()
        return pop

    def _on_port_picked(self, node_name: str, ifno: int, short_name: str, pop: Gtk.Popover) -> None:
        pop.popdown()
        if self.canvas.pending_link_src is None:
            self.canvas.pending_link_src = (node_name, ifno, short_name)
            self._set_hint("hint.link_source", node=node_name, port=short_name)
            self.canvas.queue_draw()
            return

        src_node, src_if, src_lbl = self.canvas.pending_link_src
        self.canvas.pending_link_src = None
        if src_node == node_name and src_if == ifno:
            return
        try:
            lk = self.runtime.connect_nodes(src_node, src_if, node_name, ifno)
            self._set_hint("hint.linked", id=lk.id, a_node=src_node, a_port=src_lbl, b_node=node_name, b_port=short_name)
        except Exception as exc:
            self.log_event(self.tr("log.link_err", err=exc))
        self.canvas.queue_draw()

    def show_node_context_menu(self, parent: Gtk.Widget, sx: float, sy: float, node_name: str) -> None:
        """Popup menu for node lifecycle, console, capture, and delete."""
        pop = Gtk.Popover()
        pop.set_parent(parent)
        rect = Gdk.Rectangle()
        rect.x, rect.y, rect.width, rect.height = int(sx), int(sy), 1, 1
        pop.set_pointing_to(rect)

        vbox = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        pop.set_child(vbox)
        running = self.runtime.is_running(node_name)
        model = get_model(self.topology.get_node(node_name).model)

        def add_item(title: str, handler: Callable[[], None], sensitive: bool = True) -> None:
            b = Gtk.Button(label=title)
            b.set_sensitive(sensitive)
            b.connect("clicked", lambda _btn: (pop.popdown(), handler()))
            vbox.append(b)

        if model.kind != "hub":
            add_item(self.tr("menu.open_tab"), lambda: self.open_console_for_node(node_name, auto_start=True))
            add_item(self.tr("menu.open_ext"), lambda: self.open_external_terminal(node_name), sensitive=running)
        if not running:
            add_item(self.tr("menu.start_node"), lambda: self._start_node_async(node_name))
        else:
            add_item(self.tr("menu.stop_node"), lambda: self._stop_node_async(node_name))
            add_item(self.tr("menu.restart_node"), lambda: self._restart_node_async(node_name))

        # Quick capture toggles for connected interfaces
        for ifno in self.topology.connected_ifnos(node_name):
            lbl = self.if_short_label(node_name, ifno)
            active = any(n == node_name and i == ifno for n, i, _, _ in self.runtime.fabric.active_captures())
            if active:
                add_item(self.tr("menu.stop_cap", lbl=lbl), lambda i=ifno: self._stop_capture(node_name, i))
            else:
                add_item(self.tr("menu.start_cap", lbl=lbl), lambda i=ifno: self._start_capture(node_name, i))

        if model.kind != "hub":
            add_item(self.tr("menu.wipe_disks"), lambda: self._wipe_node_async(node_name))
        add_item(self.tr("menu.delete_node"), lambda: self._delete_node(node_name))
        pop.popup()

    def show_link_context_menu(self, parent: Gtk.Widget, sx: float, sy: float, link: LinkSpec) -> None:
        """Popup menu for cable capture and disconnection."""
        pop = Gtk.Popover()
        pop.set_parent(parent)
        rect = Gdk.Rectangle()
        rect.x, rect.y, rect.width, rect.height = int(sx), int(sy), 1, 1
        pop.set_pointing_to(rect)

        vbox = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        pop.set_child(vbox)
        for end_node, end_if in ((link.a_node, link.a_ifno), (link.b_node, link.b_ifno)):
            lbl = f"{end_node}:{self.if_short_label(end_node, end_if)}"
            active = any(n == end_node and i == end_if for n, i, _, _ in self.runtime.fabric.active_captures())
            title = self.tr("menu.stop_cap_end", lbl=lbl) if active else self.tr("menu.cap_end", lbl=lbl)
            b = Gtk.Button(label=title)
            if active:
                b.connect("clicked", lambda _b, n=end_node, i=end_if: (pop.popdown(), self._stop_capture(n, i)))
            else:
                b.connect("clicked", lambda _b, n=end_node, i=end_if: (pop.popdown(), self._start_capture(n, i)))
            vbox.append(b)

        del_btn = Gtk.Button(label=self.tr("menu.delete_link", id=link.id))
        del_btn.connect("clicked", lambda _b: (pop.popdown(), self._delete_link(link.id)))
        vbox.append(del_btn)
        pop.popup()

    def _start_capture(self, node_name: str, ifno: int) -> None:
        out = self.runtime.start_capture(node_name, ifno)
        self.log_event(self.tr("log.cap_write", path=out))
        self.canvas.queue_draw()

    def _stop_capture(self, node_name: str, ifno: int) -> None:
        self.runtime.stop_capture(node_name, ifno)
        self.canvas.queue_draw()

    def _delete_link(self, link_id: str) -> None:
        self.runtime.disconnect_link(link_id)
        if self.canvas.selected_link == link_id:
            self.canvas.selected_link = None
        self.canvas.queue_draw()

    def _delete_node(self, node_name: str) -> None:
        self._close_console_tab(node_name)
        self.runtime.stop_node(node_name)
        self.topology.remove_node(node_name)
        if self.canvas.selected_node == node_name:
            self.canvas.selected_node = None
        self.canvas.queue_draw()
        self.log_event(self.tr("log.deleted_node", name=node_name))

    def _run_bg(self, work: Callable[[], None]) -> None:
        def wrapper() -> None:
            try:
                work()
            except Exception as exc:
                GLib.idle_add(self._append_log_idle, self.tr("log.error", err=exc))
            finally:
                GLib.idle_add(self._refresh_canvas_idle)

        threading.Thread(target=wrapper, daemon=True).start()

    def _refresh_canvas_idle(self) -> bool:
        self.canvas.queue_draw()
        return GLib.SOURCE_REMOVE

    def _start_node_async(self, node_name: str) -> None:
        def work() -> None:
            rn = self.runtime.start_node(node_name)
            if rn.console_hub is not None:
                GLib.idle_add(self._attach_console_if_open, node_name, rn.console_hub)

        self._run_bg(work)

    def _stop_node_async(self, node_name: str) -> None:
        self._run_bg(lambda: self.runtime.stop_node(node_name))

    def _restart_node_async(self, node_name: str) -> None:
        def work() -> None:
            self.runtime.stop_node(node_name)
            rn = self.runtime.start_node(node_name)
            if rn.console_hub is not None:
                GLib.idle_add(self._attach_console_if_open, node_name, rn.console_hub)

        self._run_bg(work)

    def _wipe_node_async(self, node_name: str) -> None:
        self._run_bg(lambda: self.runtime.wipe_node(node_name))

    def _start_all_async(self) -> None:
        def work() -> None:
            self.runtime.start_all()
            for n in self.topology.nodes:
                hub = self.runtime.get_console_hub(n.name)
                if hub is not None:
                    GLib.idle_add(self._attach_console_if_open, n.name, hub)

        self._run_bg(work)

    def _stop_all_async(self) -> None:
        self._run_bg(lambda: self.runtime.stop_all())

    def _attach_console_if_open(self, node_name: str, hub: SerialConsoleHub) -> bool:
        tab = self._console_tabs.get(node_name)
        if tab is not None:
            tab.attach(hub)
        return GLib.SOURCE_REMOVE

    def open_console_for_node(self, node_name: str, auto_start: bool = True) -> None:
        """Open (or focus) the built-in VTE console tab for `node_name`."""
        model = get_model(self.topology.get_node(node_name).model)
        if model.kind == "hub":
            return
        tab = self._console_tabs.get(node_name)
        if tab is None:
            tab = ConsoleTabWidget(node_name, self)
            self._console_tabs[node_name] = tab
            hdr = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
            hdr.append(Gtk.Label(label=node_name))
            close_btn = Gtk.Button(label="×")
            close_btn.add_css_class("flat")
            close_btn.connect("clicked", lambda _b, nm=node_name: self._close_console_tab(nm))
            hdr.append(close_btn)
            page_idx = self.dock_tabs.append_page(tab, hdr)
            self.dock_tabs.set_current_page(page_idx)
        else:
            idx = self.dock_tabs.page_num(tab)
            if idx >= 0:
                self.dock_tabs.set_current_page(idx)

        hub = self.runtime.get_console_hub(node_name)
        if hub is not None:
            tab.attach(hub)
        elif auto_start:
            self._start_node_async(node_name)

    def _close_console_tab(self, node_name: str) -> None:
        tab = self._console_tabs.pop(node_name, None)
        if tab is None:
            return
        tab.detach()
        idx = self.dock_tabs.page_num(tab)
        if idx >= 0:
            self.dock_tabs.remove_page(idx)

    def open_external_terminal(self, node_name: str) -> None:
        """Launch a standalone terminal window running `hcl console` if available."""
        topo_file = self.topo_path
        if topo_file is None:
            tmp = self._project_dir() / f"{self.topology.name}.hcl.json"
            self.topology.save(tmp)
            topo_file = tmp
        pkg_root = Path(__file__).resolve().parent.parent
        py_exe = shutil.which("python3") or sys.executable
        cmd_inner = (
            f"PYTHONPATH={shlex.quote(str(pkg_root))} {shlex.quote(py_exe)} -m hcl_linux "
            f"--workspace {shlex.quote(str(self.paths.workspace))} "
            f"console {shlex.quote(str(topo_file))} {shlex.quote(node_name)}"
        )
        for term in ("ptyxis", "xdg-terminal-exec", "gnome-terminal", "konsole", "xterm"):
            exe = shutil.which(term)
            if exe:
                subprocess.Popen([exe, "--", "bash", "-lc", cmd_inner], start_new_session=True)
                self.log_event(self.tr("log.launched_term", term=term, node=node_name))
                return
        self.log_event(self.tr("log.no_term", file=topo_file, node=node_name))

    def log_event(self, msg: str) -> None:
        """Append timestamped log line on main thread."""
        buf = self.log_view.get_buffer()
        ts = time.strftime("%H:%M:%S")
        end_it = buf.get_end_iter()
        buf.insert(end_it, f"[{ts}] {msg}\n")

    def _append_log_idle(self, msg: str) -> bool:
        self.log_event(msg)
        return GLib.SOURCE_REMOVE

    def _refresh_capture_label(self) -> None:
        caps = self.runtime.capture_status()
        if not caps:
            self.capture_lbl.set_text(self.tr("cap.none"))
        else:
            desc = " | ".join(
                self.tr("cap.pkt_item", node=c["node"], ifno=c["ifno"], packets=c["packets"], file=Path(c["path"]).name)
                for c in caps
            )
            self.capture_lbl.set_text(self.tr("cap.active", desc=desc))

    def _periodic_refresh(self) -> bool:
        self._refresh_capture_label()
        self.canvas.queue_draw()
        return True

    def _load_topology(self, path: Path) -> None:
        for nm in list(self._console_tabs):
            self._close_console_tab(nm)
        self.runtime.stop_all()
        self.topo_path = path
        self.topology = Topology.load(path)
        self.runtime = self._make_runtime()
        self._update_title()
        self.canvas.queue_draw()
        self.log_event(self.tr("log.loaded", path=path))

    def _action_new(self) -> None:
        for nm in list(self._console_tabs):
            self._close_console_tab(nm)
        self.runtime.stop_all()
        self.topo_path = None
        self.topology = Topology(name="untitled")
        self.runtime = self._make_runtime()
        self._update_title()
        self.canvas.queue_draw()
        self.log_event(self.tr("log.new_topo"))

    def _action_save(self) -> None:
        if self.topo_path is None:
            self._action_save_as()
            return
        self.topology.save(self.topo_path)
        self.log_event(self.tr("log.saved", path=self.topo_path))

    def _action_save_as(self) -> None:
        dlg = Gtk.FileDialog.new()
        dlg.set_initial_name(f"{self.topology.name}.hcl.json")

        def on_done(d: Gtk.FileDialog, res: Gio.AsyncResult) -> None:
            try:
                gfile = d.save_finish(res)
                if gfile and gfile.get_path():
                    p = Path(gfile.get_path())
                    self.topo_path = p
                    self.topology.name = p.stem.replace(".hcl", "")
                    self.topology.save(p)
                    self.runtime.project_dir = self._project_dir()
                    self._update_title()
                    self.log_event(self.tr("log.saved_as", path=p))
            except Exception:
                pass

        dlg.save(self, None, on_done)

    def _action_open(self) -> None:
        dlg = Gtk.FileDialog.new()

        def on_done(d: Gtk.FileDialog, res: Gio.AsyncResult) -> None:
            try:
                gfile = d.open_finish(res)
                if gfile and gfile.get_path():
                    self._load_topology(Path(gfile.get_path()))
            except Exception:
                pass

        dlg.open(self, None, on_done)

    def _on_close_request(self, _win: Gtk.Window) -> bool:
        for nm in list(self._console_tabs):
            self._close_console_tab(nm)
        self.runtime.stop_all()
        return False


def run_gui(paths: AssetPaths, topo_path: Path | None = None, lang: str | None = None) -> int:
    """Ensure assets are initialized and launch GTK4 HCL desktop application."""
    initialize_assets(paths)
    app = Gtk.Application(application_id=APP_ID)
    exit_holder = [0]

    def on_activate(gtk_app: Gtk.Application) -> None:
        win = HclMainWindow(gtk_app, paths, topo_path=topo_path, lang=lang)
        win.present()

    app.connect("activate", on_activate)
    exit_holder[0] = app.run(None)
    return exit_holder[0]
