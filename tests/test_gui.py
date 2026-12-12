"""GTK4 + Rsvg + Vte GUI instantiation and Cairo render test (via gtk4-broadwayd)."""

import os
from pathlib import Path
import subprocess
import tempfile
import unittest

import cairo


class TestGtk4Gui(unittest.TestCase):
    """Verify GUI window, SVG/PNG palette, canvas drawing, cabling, and VTE tabs headless."""

    def test_gui_offscreen_under_broadwayd(self) -> None:
        bd = subprocess.Popen(
            ["gtk4-broadwayd", ":19"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        try:
            with tempfile.TemporaryDirectory() as td:
                script = f"""
import gi
gi.require_version('Gtk', '4.0')
from gi.repository import Gtk
from pathlib import Path
import cairo

from hcl_linux.app_icon import APP_ID
from hcl_linux.config import AssetPaths
from hcl_linux.gui import HclMainWindow

Gtk.init()
app = Gtk.Application(application_id='org.hcllinux.TestGui')
app.register(None)
paths = AssetPaths.from_workspace()
topo_path = Path({td!r}) / 'gui_test.hcl.json'
win = HclMainWindow(app, paths, topo_path=None)
assert win.get_icon_name() == APP_ID

# Add nodes programmatically via window helpers
r1 = win.add_device_at('MSR36-20', 140.0, 140.0)
sw = win.add_device_at('S6850', 340.0, 140.0)
hub = win.add_device_at('Hub', 520.0, 140.0)
ow = win.add_device_at('OpenWrt', 520.0, 300.0)
assert len(win.topology.nodes) == 4

# Link R1:GE0/0 <-> SW1:GE1/0/1 and SW1:GE1/0/2 <-> Hub1:P1
win.btn_mode_link.set_active(True)
assert win.canvas.mode == 'link'
pop = Gtk.Popover()
win._on_port_picked(r1.name, 0, 'GE0/0', pop)
win._on_port_picked(sw.name, 1, 'GE1/0/1', pop)
win._on_port_picked(sw.name, 2, 'GE1/0/2', pop)
win._on_port_picked(hub.name, 0, 'P1', pop)
win._on_port_picked(hub.name, 1, 'P2', pop)
win._on_port_picked(ow.name, 0, 'eth0', pop)
assert len(win.topology.links) == 3

# Verify port picker popovers allocate full unclipped natural width for router and 55-port switch
from gi.repository import GLib
win.present()
ctx = GLib.MainContext.default()
for _ in range(20):
    ctx.iteration(False)

for node, min_w in ((r1, 180), (sw, 300)):
    p_pop = win.handle_link_click(win.canvas, node.x, node.y, node)
    for _ in range(20):
        ctx.iteration(False)
    scr = p_pop.get_child().get_last_child()
    ch = scr.get_child()
    _, ch_nat, _, _ = ch.measure(Gtk.Orientation.HORIZONTAL, -1)
    assert ch_nat >= min_w, 'Port list natural width too small: ' + str(ch_nat)
    assert scr.get_width() >= ch_nat, 'Port ScrolledWindow clipped: ' + str(scr.get_width()) + ' < ' + str(ch_nat)
    # Check first child button also received its full natural width
    btn = ch.get_first_child()
    _, btn_nat, _, _ = btn.measure(Gtk.Orientation.HORIZONTAL, -1)
    assert btn.get_width() >= btn_nat, 'Port button clipped: ' + str(btn.get_width()) + ' < ' + str(btn_nat)
    p_pop.popdown()

# Open VTE console tab and feed ANSI bytes
win.open_console_for_node(r1.name, auto_start=False)
assert r1.name in win._console_tabs
win._console_tabs[r1.name].term.feed(b'\\r\\n<H3C>display version\\r\\n')

# Exercise live Chinese / English language switching without persistence side-effects
win.set_language('zh', persist=False)
assert win.btn_mode_link.get_label() == '连接链路'
assert win._hdr_buttons['hdr.start_all'].get_label() == '全部启动'
assert win.events_tab_lbl.get_text() == '事件与抓包'
assert win._console_tabs[r1.name]._ext_btn.get_label() == '独立终端'
win.set_language('en', persist=False)
assert win.btn_mode_link.get_label() == 'Connect Link'
assert win._hdr_buttons['hdr.start_all'].get_label() == 'Start All'
assert win.events_tab_lbl.get_text() == 'Events & Captures'
assert win._console_tabs[r1.name]._ext_btn.get_label() == 'Pop Out'

# Exercise full Cairo + librsvg canvas draw callback at 1024x700
surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, 1024, 700)
cr = cairo.Context(surf)
win.canvas._on_draw(win.canvas, cr, 1024, 700)

# Verify hit-testing & topology save/load
assert win.canvas._hit_node(140.0, 140.0).name == r1.name
assert win.canvas._hit_link(240.0, 140.0) is not None
win.topology.save(topo_path)
win._load_topology(topo_path)
assert len(win.topology.nodes) == 4
assert len(win.topology.links) == 3
win.runtime.stop_all()
win.destroy()
print('GUI_TEST_OK')
"""
                import time
                time.sleep(0.3)
                res = subprocess.run(
                    ["python3", "-c", script],
                    env={**os.environ, "GDK_BACKEND": "broadway", "BROADWAY_DISPLAY": ":19"},
                    capture_output=True,
                    text=True,
                    check=False,
                )
                self.assertEqual(res.returncode, 0, msg=f"stderr={res.stderr}\nstdout={res.stdout}")
                self.assertIn("GUI_TEST_OK", res.stdout)
        finally:
            bd.terminate()
            bd.wait(timeout=3)


if __name__ == "__main__":
    unittest.main(verbosity=2)
