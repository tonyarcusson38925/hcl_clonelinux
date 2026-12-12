"""Command-line interface for HCL Linux."""

import argparse
import json
import os
from pathlib import Path
import select
import shutil
import socket
import subprocess
import sys
import termios
import time
import tty
from typing import Any

from hcl_linux.app_icon import install_desktop_integration, uninstall_desktop_integration
from hcl_linux.assets import initialize_assets
from hcl_linux.config import AssetPaths
from hcl_linux.i18n import (
    LANG_DISPLAY_NAMES,
    load_lang_preference,
    save_lang_preference,
    tr,
    tr_category,
    tr_model_desc,
)
from hcl_linux.models import DEVICE_MODELS, get_model
from hcl_linux.topology import InterfaceResolver, Topology
from hcl_linux.vm import LabRuntime


def _project_dir_for(paths: AssetPaths, topo_path: Path, topo: Topology) -> Path:
    """Resolve runtime directory inside workspace/projects/<project_name>."""
    safe_name = topo_path.stem.replace(".hcl", "") or topo.name
    return paths.projects_dir / safe_name


def _send_ctl(ctl_sock: Path, payload: dict[str, Any]) -> dict[str, Any]:
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.settimeout(15.0)
    s.connect(str(ctl_sock))
    try:
        s.sendall((json.dumps(payload) + "\n").encode("utf-8"))
        buf = bytearray()
        while True:
            chunk = s.recv(4096)
            if not chunk:
                break
            buf.extend(chunk)
            if b"\n" in buf:
                break
        return json.loads(buf.decode("utf-8"))
    finally:
        s.close()


def _cmd_init_assets(args: argparse.Namespace, paths: AssetPaths) -> int:
    src_dir = Path(args.from_dir).resolve() if args.from_dir else None
    print(f"Initializing HCL Linux assets into {paths.assets_dir} ...")
    summary = initialize_assets(paths, source_app_dir=src_dir, force=args.force)
    print(
        f"Done: {summary.images_count} disk images, {summary.kernels_count} kernels, "
        f"{summary.configs_count} device configs, {summary.icons_count} UI icons."
    )
    return 0


def _cmd_models(args: argparse.Namespace, paths: AssetPaths) -> int:
    lang = load_lang_preference(paths, getattr(args, "lang", None))
    res = InterfaceResolver(paths) if paths.device_info_ini.exists() else None
    print(
        f"{tr('cli.col.model', lang):<18} {tr('cli.col.category', lang):<10} "
        f"{tr('cli.col.kind', lang):<12} {tr('cli.col.ram', lang):<6} "
        f"{tr('cli.col.ports', lang):<6} {tr('cli.col.notes', lang)}"
    )
    print("-" * 78)
    for m in DEVICE_MODELS:
        port_cnt = len(res.list_interfaces(m.key)) if res else m.default_ports
        cat = tr_category(m.category, lang)
        note = tr("cli.login", lang, cred=m.default_login) if m.default_login else tr_model_desc(m.key, m.description, lang)
        print(f"{m.key:<18} {cat:<10} {m.kind:<12} {m.ram_mb:<6} {port_cnt:<6} {note}")
    return 0


def _cmd_init_topo(args: argparse.Namespace, paths: AssetPaths) -> int:
    topo_path = Path(args.file).resolve()
    name = args.name or topo_path.stem.replace(".hcl", "")
    topo = Topology(name=name)
    topo.save(topo_path)
    print(f"Created topology: {topo_path}")
    return 0


def _cmd_add_node(args: argparse.Namespace, paths: AssetPaths) -> int:
    topo_path = Path(args.file).resolve()
    topo = Topology.load(topo_path)
    node = topo.add_node(args.model, name=args.name, x=args.x, y=args.y, ram_mb=args.ram)
    topo.save(topo_path)
    print(f"Added node {node.name} (model={node.model}, id={node.node_id}, console_port={node.console_port})")
    return 0


def _parse_endpoint(token: str) -> tuple[str, str]:
    if ":" not in token:
        raise ValueError(f"Expected <node>:<interface>, got: {token}")
    node, iface = token.split(":", 1)
    return node.strip(), iface.strip()


def _cmd_add_link(args: argparse.Namespace, paths: AssetPaths) -> int:
    topo_path = Path(args.file).resolve()
    topo = Topology.load(topo_path)
    res = InterfaceResolver(paths)
    a_name, a_tok = _parse_endpoint(args.src)
    b_name, b_tok = _parse_endpoint(args.dst)
    a_if = res.resolve_ifno(topo.get_node(a_name).model, a_tok)
    b_if = res.resolve_ifno(topo.get_node(b_name).model, b_tok)
    proj_dir = _project_dir_for(paths, topo_path, topo)
    ctl = proj_dir / ".run" / "ctl.sock"
    lk = topo.add_link(a_name, a_if.ifno, b_name, b_if.ifno)
    topo.save(topo_path)
    if ctl.exists():
        _send_ctl(ctl, {"cmd": "link_add", "a_node": a_name, "a_ifno": a_if.ifno, "b_node": b_name, "b_ifno": b_if.ifno})
    print(f"Added link {lk.id}: {a_name}:{a_if.short_name} <-> {b_name}:{b_if.short_name}")
    return 0


def _cmd_up(args: argparse.Namespace, paths: AssetPaths) -> int:
    initialize_assets(paths)
    topo_path = Path(args.file).resolve()
    topo = Topology.load(topo_path)
    proj_dir = _project_dir_for(paths, topo_path, topo)
    ctl = proj_dir / ".run" / "ctl.sock"

    if ctl.exists():
        try:
            resp = _send_ctl(ctl, {"cmd": "start", "nodes": args.nodes or []})
            if resp.get("ok"):
                print("Started nodes via active lab daemon.")
                return 0
        except OSError:
            ctl.unlink(missing_ok=True)

    if args.daemon:
        pkg_root = Path(__file__).resolve().parent.parent
        env = os.environ.copy()
        env["PYTHONPATH"] = str(pkg_root) + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
        cmd = [
            sys.executable,
            "-m",
            "hcl_linux",
            "--workspace",
            str(paths.workspace),
            "_serve",
            str(topo_path),
            *(args.nodes or []),
        ]
        log_f = proj_dir / "daemon.log"
        proj_dir.mkdir(parents=True, exist_ok=True)
        with log_f.open("wb") as fh:
            subprocess.Popen(cmd, stdout=fh, stderr=subprocess.STDOUT, env=env, start_new_session=True)
        for _ in range(50):
            if ctl.exists():
                try:
                    if _send_ctl(ctl, {"cmd": "status"}).get("ok"):
                        print(f"Lab daemon running in background (ctl: {ctl})")
                        return 0
                except OSError:
                    pass
            time.sleep(0.1)
        print("Timed out waiting for background lab daemon.", file=sys.stderr)
        return 1

    return _run_foreground(topo_path, args.nodes or None, paths)


def _run_foreground(topo_path: Path, node_names: list[str] | None, paths: AssetPaths) -> int:
    topo = Topology.load(topo_path)
    proj_dir = _project_dir_for(paths, topo_path, topo)
    rt = LabRuntime(paths, topo, proj_dir, on_event=lambda msg: print(f"[hcl] {msg}", flush=True))
    rt.start_control_server()
    rt.start_all(node_names)
    print(f"Lab '{topo.name}' active. Ctrl+C to stop all nodes.")
    try:
        while not rt.shutdown_event.wait(timeout=0.5):
            pass
    except KeyboardInterrupt:
        print("\nStopping lab...", flush=True)
    finally:
        rt.stop_all()
    return 0


def _cmd_serve(args: argparse.Namespace, paths: AssetPaths) -> int:
    return _run_foreground(Path(args.file).resolve(), args.nodes or None, paths)


def _cmd_down(args: argparse.Namespace, paths: AssetPaths) -> int:
    topo_path = Path(args.file).resolve()
    topo = Topology.load(topo_path)
    proj_dir = _project_dir_for(paths, topo_path, topo)
    ctl = proj_dir / ".run" / "ctl.sock"
    if not ctl.exists():
        print("Lab is not running.")
        return 0
    resp = _send_ctl(ctl, {"cmd": "stop", "nodes": args.nodes or []})
    print("Stopped." if resp.get("ok") else f"Error: {resp}")
    return 0 if resp.get("ok") else 1


def _cmd_status(args: argparse.Namespace, paths: AssetPaths) -> int:
    topo_path = Path(args.file).resolve()
    topo = Topology.load(topo_path)
    proj_dir = _project_dir_for(paths, topo_path, topo)
    ctl = proj_dir / ".run" / "ctl.sock"
    if ctl.exists():
        try:
            resp = _send_ctl(ctl, {"cmd": "status"})
            rows = resp["nodes"]
            caps = resp.get("captures", [])
            for r in rows:
                print(f"{r['name']:<14} {r['model']:<18} {r['state']:<8} pid={r['pid']} console=127.0.0.1:{r['console_port']}")
            for c in caps:
                print(f"CAPTURE {c['node']}#{c['ifno']} -> {c['path']} ({c['packets']} pkts)")
            return 0
        except OSError:
            pass
    for n in topo.nodes:
        m = get_model(n.model)
        print(f"{n.name:<14} {n.model:<18} stopped  ram={n.ram_mb or m.ram_mb}M")
    return 0


def _cmd_capture(args: argparse.Namespace, paths: AssetPaths) -> int:
    topo_path = Path(args.file).resolve()
    topo = Topology.load(topo_path)
    proj_dir = _project_dir_for(paths, topo_path, topo)
    ctl = proj_dir / ".run" / "ctl.sock"
    node_name, if_tok = _parse_endpoint(args.endpoint)
    res = InterfaceResolver(paths)
    ifspec = res.resolve_ifno(topo.get_node(node_name).model, if_tok)
    if args.action == "start":
        resp = _send_ctl(ctl, {"cmd": "capture_start", "node": node_name, "ifno": ifspec.ifno, "path": args.out})
        print(f"Capturing {node_name}:{ifspec.short_name} -> {resp.get('path')}")
        return 0
    resp = _send_ctl(ctl, {"cmd": "capture_stop", "node": node_name, "ifno": ifspec.ifno, "path": args.out})
    print(f"Stopped capture ({resp.get('closed', 0)} closed)")
    return 0


def _cmd_console(args: argparse.Namespace, paths: AssetPaths) -> int:
    topo_path = Path(args.file).resolve()
    topo = Topology.load(topo_path)
    proj_dir = _project_dir_for(paths, topo_path, topo)
    con_sock = proj_dir / ".run" / f"con_{args.node}.sock"
    if not con_sock.exists():
        print(f"Console socket not found for {args.node}. Start the lab first.", file=sys.stderr)
        return 1
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    sock.connect(str(con_sock))
    print(f"Connected to {args.node} console. Press Ctrl+] to detach.\r\n", flush=True)
    stdin_fd = sys.stdin.fileno()
    is_tty = os.isatty(stdin_fd)
    old_attrs = termios.tcgetattr(stdin_fd) if is_tty else None
    try:
        if is_tty:
            tty.setraw(stdin_fd)
        while True:
            rlist, _, _ = select.select([sock, stdin_fd], [], [])
            if sock in rlist:
                data = sock.recv(4096)
                if not data:
                    break
                os.write(sys.stdout.fileno(), data)
            if stdin_fd in rlist:
                ch = os.read(stdin_fd, 1024)
                if not ch or b"\x1d" in ch:  # Ctrl+]
                    break
                sock.sendall(ch)
    finally:
        if old_attrs is not None:
            termios.tcsetattr(stdin_fd, termios.TCSADRAIN, old_attrs)
        sock.close()
        print("\r\nDetached.")
    return 0


def _cmd_gui(args: argparse.Namespace, paths: AssetPaths) -> int:
    from hcl_linux.gui import run_gui

    topo_path = Path(args.file).resolve() if args.file else None
    return run_gui(paths, topo_path=topo_path, lang=getattr(args, "lang", None))


def _cmd_lang(args: argparse.Namespace, paths: AssetPaths) -> int:
    if args.set_lang:
        saved = save_lang_preference(paths, args.set_lang)
        print(tr("cli.lang_saved", saved, code=saved, name=LANG_DISPLAY_NAMES[saved]))
        return 0
    cur = load_lang_preference(paths, getattr(args, "lang", None))
    print(tr("cli.lang_current", cur, code=cur, name=LANG_DISPLAY_NAMES[cur]))
    return 0


def _cmd_install_desktop(args: argparse.Namespace, paths: AssetPaths) -> int:
    lang = load_lang_preference(paths, getattr(args, "lang", None))
    data_home = Path(args.data_home).resolve() if args.data_home else None
    if args.uninstall:
        removed = uninstall_desktop_integration(data_home=data_home)
        print(tr("cli.desktop_removed", lang, count=len(removed)))
        return 0
    desktop_path, icons = install_desktop_integration(paths, data_home=data_home)
    print(tr("cli.desktop_installed", lang, path=desktop_path))
    print(tr("cli.desktop_icons", lang, count=len(icons), sample=icons[-1].name))
    return 0


def build_parser() -> argparse.ArgumentParser:
    """Create CLI argument parser."""
    p = argparse.ArgumentParser(prog="hcl", description="Native Linux H3C Cloud Lab (HCL) Emulator")
    p.add_argument("--workspace", help="Override HCL workspace root directory")
    p.add_argument("--lang", choices=["zh", "en"], help="Override display language (zh/en)")
    sub = p.add_subparsers(dest="subcmd", required=True)

    p_init = sub.add_parser("init-assets", help="Extract QEMU images, kernels, configs, and icons from HCL setup")
    p_init.add_argument("--from-dir", help="Use an already-extracted HCL app directory instead of Setup.zip")
    p_init.add_argument("--force", action="store_true", help="Re-extract even if assets already exist")

    sub.add_parser("models", help="List supported virtual device models")

    p_new = sub.add_parser("init", help="Create an empty .hcl.json topology file")
    p_new.add_argument("file", help="Path to topology file (e.g., lab.hcl.json)")
    p_new.add_argument("--name", help="Topology display name")

    p_an = sub.add_parser("add-node", help="Add a device node to a topology")
    p_an.add_argument("file")
    p_an.add_argument("model")
    p_an.add_argument("--name")
    p_an.add_argument("--x", type=float, default=180.0)
    p_an.add_argument("--y", type=float, default=180.0)
    p_an.add_argument("--ram", type=int)

    p_al = sub.add_parser("add-link", help="Connect two node interfaces (<node>:<ifname>)")
    p_al.add_argument("file")
    p_al.add_argument("src")
    p_al.add_argument("dst")

    p_up = sub.add_parser("up", help="Boot topology nodes")
    p_up.add_argument("file")
    p_up.add_argument("nodes", nargs="*")
    p_up.add_argument("-d", "--daemon", action="store_true", help="Run lab daemon in background")

    p_srv = sub.add_parser("_serve", help=argparse.SUPPRESS)
    p_srv.add_argument("file")
    p_srv.add_argument("nodes", nargs="*")

    p_dn = sub.add_parser("down", help="Stop running nodes")
    p_dn.add_argument("file")
    p_dn.add_argument("nodes", nargs="*")

    p_st = sub.add_parser("status", help="Show node and capture status")
    p_st.add_argument("file")

    p_cap = sub.add_parser("capture", help="Start or stop PCAP packet capture on <node>:<ifname>")
    p_cap.add_argument("action", choices=["start", "stop"])
    p_cap.add_argument("file")
    p_cap.add_argument("endpoint")
    p_cap.add_argument("--out", help="Output .pcap path")

    p_con = sub.add_parser("console", help="Attach interactively to a running node's serial console")
    p_con.add_argument("file")
    p_con.add_argument("node")

    p_gui = sub.add_parser("gui", help="Launch GTK4 visual topology workbench")
    p_gui.add_argument("file", nargs="?", help="Optional .hcl.json topology to open")

    p_dt = sub.add_parser("install-desktop", help="Install HCL Linux .desktop launcher and hicolor SVG/PNG icons")
    p_dt.add_argument("--uninstall", action="store_true", help="Remove installed .desktop entry and icons")
    p_dt.add_argument("--data-home", help="Override XDG data home directory (default ~/.local/share)")

    p_lang = sub.add_parser("lang", help="Show or set default UI/CLI language (zh/en)")
    p_lang.add_argument("set_lang", nargs="?", choices=["zh", "en"], help="Persist default language")

    return p


def main(argv: list[str] | None = None) -> int:
    """CLI entrypoint."""
    parser = build_parser()
    args = parser.parse_args(argv)
    ws = Path(args.workspace).resolve() if args.workspace else None
    paths = AssetPaths.from_workspace(ws)

    dispatch = {
        "init-assets": _cmd_init_assets,
        "models": _cmd_models,
        "init": _cmd_init_topo,
        "add-node": _cmd_add_node,
        "add-link": _cmd_add_link,
        "up": _cmd_up,
        "_serve": _cmd_serve,
        "down": _cmd_down,
        "status": _cmd_status,
        "capture": _cmd_capture,
        "console": _cmd_console,
        "gui": _cmd_gui,
        "install-desktop": _cmd_install_desktop,
        "lang": _cmd_lang,
    }
    return dispatch[args.subcmd](args, paths)
