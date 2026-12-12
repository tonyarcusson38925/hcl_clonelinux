"""QEMU/KVM process orchestration, serial console multiplexing, and lab runtime."""

from collections import deque
from dataclasses import dataclass, field
import json
import os
from pathlib import Path
import selectors
import signal
import socket
import subprocess
import threading
import time
import uuid
from typing import Any, Callable

from hcl_linux.config import AssetPaths
from hcl_linux.models import DeviceModel, encode_dmi_serial, get_interfaces_for_model, get_model
from hcl_linux.net_switch import PortEndpoint, SwitchFabric
from hcl_linux.topology import InterfaceResolver, LinkSpec, NodeSpec, Topology


def _escape_smbios_val(val: str) -> str:
    """Escape QEMU option commas inside SMBIOS values."""
    return val.replace(",", ",,")


def _deterministic_uuid(name: str, node_id: int) -> str:
    """Return deterministic RFC 4122 UUID string for SMBIOS type 1."""
    return str(uuid.uuid5(uuid.NAMESPACE_DNS, f"hcl-linux:{node_id}:{name}"))


def _reserve_loopback_port(preferred: int = 0) -> int:
    """Find an available localhost TCP port."""
    if preferred > 0:
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            s.bind(("127.0.0.1", preferred))
            return preferred
        except OSError:
            pass
        finally:
            s.close()
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


class SerialConsoleHub:
    """Keeps QEMU TCP serial connection open and fans out I/O to GUI/CLI clients."""

    MAX_HISTORY_BYTES = 128 * 1024

    def __init__(self, node_name: str, qemu_port: int, unix_sock_path: Path | None = None) -> None:
        self.node_name = node_name
        self.qemu_port = qemu_port
        self.unix_sock_path = unix_sock_path
        self._lock = threading.Lock()
        self._history = bytearray()
        self._sinks: list[Callable[[bytes], None]] = []
        self._clients: list[socket.socket] = []
        self._qemu_sock: socket.socket | None = None
        self._srv_sock: socket.socket | None = None
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        """Start console bridge thread and optional UNIX domain multiplex socket."""
        if self._thread is not None:
            return
        if self.unix_sock_path is not None:
            self.unix_sock_path.parent.mkdir(parents=True, exist_ok=True)
            self.unix_sock_path.unlink(missing_ok=True)
            srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            srv.bind(str(self.unix_sock_path))
            srv.listen(8)
            srv.setblocking(False)
            self._srv_sock = srv
        self._thread = threading.Thread(target=self._run, name=f"hcl-con-{self.node_name}", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        """Terminate serial bridge and close sockets."""
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=2.0)
            self._thread = None
        with self._lock:
            if self._qemu_sock:
                try:
                    self._qemu_sock.close()
                except Exception:
                    pass
                self._qemu_sock = None
            for cli in self._clients:
                try:
                    cli.close()
                except Exception:
                    pass
            self._clients.clear()
            if self._srv_sock:
                try:
                    self._srv_sock.close()
                except Exception:
                    pass
                self._srv_sock = None
            if self.unix_sock_path is not None:
                self.unix_sock_path.unlink(missing_ok=True)

    def subscribe(self, cb: Callable[[bytes], None], replay: bool = True) -> None:
        """Attach an in-process listener (e.g. GUI terminal tab)."""
        with self._lock:
            self._sinks.append(cb)
            hist = bytes(self._history) if replay else b""
        if hist:
            cb(hist)

    def unsubscribe(self, cb: Callable[[bytes], None]) -> None:
        """Detach an in-process listener."""
        with self._lock:
            self._sinks = [s for s in self._sinks if s is not cb]

    def history_bytes(self) -> bytes:
        """Return buffered serial output."""
        with self._lock:
            return bytes(self._history)

    def send_bytes(self, data: bytes) -> None:
        """Forward keystrokes/bytes to the QEMU serial console."""
        with self._lock:
            qs = self._qemu_sock
        if qs is not None:
            try:
                qs.sendall(data)
            except OSError:
                pass

    def _connect_qemu(self) -> socket.socket | None:
        deadline = time.monotonic() + 12.0
        while not self._stop.is_set() and time.monotonic() < deadline:
            try:
                sock = socket.create_connection(("127.0.0.1", self.qemu_port), timeout=0.5)
                sock.setblocking(False)
                return sock
            except OSError:
                time.sleep(0.1)
        return None

    def _broadcast(self, chunk: bytes) -> None:
        with self._lock:
            self._history.extend(chunk)
            if len(self._history) > self.MAX_HISTORY_BYTES:
                del self._history[: len(self._history) - self.MAX_HISTORY_BYTES]
            sinks = list(self._sinks)
            clients = list(self._clients)
        for cb in sinks:
            try:
                cb(chunk)
            except Exception:
                pass
        dead: list[socket.socket] = []
        for cli in clients:
            try:
                cli.sendall(chunk)
            except BlockingIOError:
                pass
            except OSError:
                dead.append(cli)
        if dead:
            with self._lock:
                self._clients = [c for c in self._clients if c not in dead]
            for d in dead:
                try:
                    d.close()
                except Exception:
                    pass

    def _run(self) -> None:
        qs = self._connect_qemu()
        if qs is None:
            return
        with self._lock:
            self._qemu_sock = qs

        sel = selectors.DefaultSelector()
        sel.register(qs, selectors.EVENT_READ, data="qemu")
        if self._srv_sock is not None:
            sel.register(self._srv_sock, selectors.EVENT_READ, data="srv")

        try:
            while not self._stop.is_set():
                try:
                    events = sel.select(timeout=0.1)
                except Exception:
                    break
                for key, _ in events:
                    tag = key.data
                    if tag == "qemu":
                        try:
                            data = qs.recv(8192)
                        except BlockingIOError:
                            continue
                        except OSError:
                            data = b""
                        if not data:
                            return
                        self._broadcast(data)
                    elif tag == "srv":
                        try:
                            cli, _ = self._srv_sock.accept()
                            cli.setblocking(False)
                        except OSError:
                            continue
                        hist = self.history_bytes()
                        if hist:
                            try:
                                cli.sendall(hist)
                            except OSError:
                                cli.close()
                                continue
                        with self._lock:
                            self._clients.append(cli)
                        sel.register(cli, selectors.EVENT_READ, data="client")
                    elif tag == "client":
                        cli = key.fileobj
                        try:
                            inp = cli.recv(4096)
                        except BlockingIOError:
                            continue
                        except OSError:
                            inp = b""
                        if not inp:
                            sel.unregister(cli)
                            with self._lock:
                                if cli in self._clients:
                                    self._clients.remove(cli)
                            cli.close()
                        else:
                            self.send_bytes(inp)
        finally:
            sel.close()


@dataclass
class RunningNode:
    """State tracked for one active node instance."""

    spec: NodeSpec
    model: DeviceModel
    proc: subprocess.Popen[bytes] | None
    console_port: int
    console_hub: SerialConsoleHub | None
    data_endpoints: list[PortEndpoint] = field(default_factory=list)
    started_at: float = field(default_factory=time.time)


class LabRuntime:
    """Coordinates Topology + SwitchFabric + QEMU VMs + persistent overlays."""

    def __init__(
        self,
        paths: AssetPaths,
        topology: Topology,
        project_dir: Path,
        on_event: Callable[[str], None] | None = None,
    ) -> None:
        self.paths = paths
        self.topology = topology
        self.project_dir = project_dir.resolve()
        self.nodes_dir = self.project_dir / "nodes"
        self.run_dir = self.project_dir / ".run"
        self.captures_dir = self.project_dir / "captures"
        self.resolver = InterfaceResolver(paths)
        self.on_event = on_event
        self.fabric = SwitchFabric(on_event=self._emit)
        self._running: dict[str, RunningNode] = {}
        self._lock = threading.RLock()
        self._ctl_sock: socket.socket | None = None
        self._ctl_thread: threading.Thread | None = None
        self._ctl_stop = threading.Event()
        self.shutdown_event = threading.Event()

    def _emit(self, msg: str) -> None:
        if self.on_event:
            self.on_event(msg)

    def is_running(self, node_name: str) -> bool:
        """Return True if node is active (alive QEMU process or started virtual hub)."""
        with self._lock:
            rn = self._running.get(node_name)
            if rn is None:
                return False
            if rn.model.kind == "hub":
                return True
            if rn.proc is None or rn.proc.poll() is not None:
                return False
            return True

    def start_fabric(self) -> None:
        """Ensure background switch fabric and runtime dirs exist."""
        self.nodes_dir.mkdir(parents=True, exist_ok=True)
        self.run_dir.mkdir(parents=True, exist_ok=True)
        self.captures_dir.mkdir(parents=True, exist_ok=True)
        self.fabric.start()

    def start_control_server(self) -> Path:
        """Expose UNIX JSON-line control socket for background CLI management."""
        self.run_dir.mkdir(parents=True, exist_ok=True)
        ctl_path = self.run_dir / "ctl.sock"
        ctl_path.unlink(missing_ok=True)
        srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        srv.bind(str(ctl_path))
        srv.listen(8)
        srv.settimeout(0.25)
        self._ctl_sock = srv
        self._ctl_stop.clear()
        self._ctl_thread = threading.Thread(target=self._ctl_loop, name="hcl-ctl-srv", daemon=True)
        self._ctl_thread.start()
        return ctl_path

    def _ctl_loop(self) -> None:
        assert self._ctl_sock is not None
        while not self._ctl_stop.is_set():
            try:
                conn, _ = self._ctl_sock.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            try:
                raw = conn.recv(65536).decode("utf-8", "replace").strip()
                if not raw:
                    continue
                req = json.loads(raw)
                resp = self._handle_ctl_request(req)
                conn.sendall((json.dumps(resp) + "\n").encode("utf-8"))
            except Exception as exc:
                try:
                    conn.sendall((json.dumps({"ok": False, "error": str(exc)}) + "\n").encode("utf-8"))
                except OSError:
                    pass
            finally:
                conn.close()

    def _handle_ctl_request(self, req: dict[str, Any]) -> dict[str, Any]:
        cmd = req.get("cmd")
        if cmd == "status":
            return {"ok": True, "nodes": self.status(), "captures": self.capture_status()}
        if cmd == "start":
            names = req.get("nodes") or None
            self.start_all(names)
            return {"ok": True}
        if cmd == "stop":
            names = req.get("nodes") or None
            if names:
                for nm in names:
                    self.stop_node(nm)
            else:
                self.stop_all()
                self.shutdown_event.set()
            return {"ok": True}
        if cmd == "capture_start":
            path = self.start_capture(req["node"], int(req["ifno"]), req.get("path"))
            return {"ok": True, "path": str(path)}
        if cmd == "capture_stop":
            cnt = self.stop_capture(req["node"], int(req["ifno"]), req.get("path"))
            return {"ok": True, "closed": cnt}
        if cmd == "link_add":
            lk = self.connect_nodes(req["a_node"], int(req["a_ifno"]), req["b_node"], int(req["b_ifno"]))
            return {"ok": True, "link_id": lk.id}
        if cmd == "link_rm":
            lk = self.disconnect_link(req["link_id"])
            return {"ok": True, "link_id": lk.id}
        return {"ok": False, "error": f"Unknown command: {cmd}"}

    def _ensure_overlay(self, base_qcow: Path, overlay_qcow: Path) -> None:
        overlay_qcow.parent.mkdir(parents=True, exist_ok=True)
        if not overlay_qcow.exists():
            subprocess.run(
                ["qemu-img", "create", "-q", "-f", "qcow2", "-b", str(base_qcow), "-F", "qcow2", str(overlay_qcow)],
                check=True,
            )

    def start_node(self, node_name: str) -> RunningNode:
        """Start one node VM (or register Hub) and connect its fabric endpoints."""
        with self._lock:
            if self.is_running(node_name):
                return self._running[node_name]

            spec = self.topology.get_node(node_name)
            model = get_model(spec.model)
            self.start_fabric()

            if model.kind == "hub":
                self.fabric.register_hub(node_name)
                rn = RunningNode(spec=spec, model=model, proc=None, console_port=0, console_hub=None)
                self._running[node_name] = rn
                for lk in self.topology.links:
                    if lk.up and (lk.a_node == node_name or lk.b_node == node_name):
                        self.fabric.connect_wire(lk.a_node, lk.a_ifno, lk.b_node, lk.b_ifno)
                self._emit(f"Started {node_name} ({model.key})")
                return rn

            con_port = _reserve_loopback_port(spec.console_port)
            is_comware = model.kind == "ipe"
            ram_mb = int(spec.ram_mb or model.ram_mb)

            if is_comware:
                vm_ifmap_port = _reserve_loopback_port(spec.ifmap_port)
                ifmap_ep = self.fabric.allocate_ifmap(node_name, spec.node_id, vm_ifmap_port)
            else:
                vm_ifmap_port = 0
                ifmap_ep = None

            connected_ifnos = self.topology.connected_ifnos(node_name)
            data_eps: list[PortEndpoint] = []

            if is_comware:
                total_data = min(24, max(6, len(connected_ifnos) + 3))
                for idx in range(total_data):
                    ifno = connected_ifnos[idx] if idx < len(connected_ifnos) else -1
                    nicid = 2 + idx
                    ep = self.fabric.allocate_data_port(node_name, spec.node_id, ifno, nicid, True)
                    data_eps.append(ep)
            else:
                max_ifno = max(connected_ifnos, default=-1)
                total_data = min(12, max(model.default_ports, max_ifno + 1))
                for ifno in range(total_data):
                    ep = self.fabric.allocate_data_port(node_name, spec.node_id, ifno, ifno, False)
                    data_eps.append(ep)

            cmd = self._build_qemu_cmd(spec, model, ram_mb, con_port, vm_ifmap_port, ifmap_ep.ctl_port if ifmap_ep else 0, data_eps)
            log_path = self.nodes_dir / node_name / "qemu.log"
            log_path.parent.mkdir(parents=True, exist_ok=True)
            log_fh = log_path.open("wb")
            try:
                proc = subprocess.Popen(cmd, stdout=log_fh, stderr=subprocess.STDOUT, start_new_session=True)
            finally:
                log_fh.close()

            con_sock_path = self.run_dir / f"con_{node_name}.sock"
            hub = SerialConsoleHub(node_name, con_port, unix_sock_path=con_sock_path)
            hub.start()

            rn = RunningNode(
                spec=spec,
                model=model,
                proc=proc,
                console_port=con_port,
                console_hub=hub,
                data_endpoints=data_eps,
            )
            self._running[node_name] = rn

            for lk in self.topology.links:
                if lk.up and (lk.a_node == node_name or lk.b_node == node_name):
                    self.fabric.connect_wire(lk.a_node, lk.a_ifno, lk.b_node, lk.b_ifno)

            self._emit(f"Started {node_name} ({model.key}, PID {proc.pid}, console 127.0.0.1:{con_port})")
            return rn

    def _build_qemu_cmd(
        self,
        spec: NodeSpec,
        model: DeviceModel,
        ram_mb: int,
        con_port: int,
        vm_ifmap_port: int,
        ctl_ifmap_port: int,
        data_eps: list[PortEndpoint],
    ) -> list[str]:
        kvm_ok = os.path.exists("/dev/kvm") and os.access("/dev/kvm", os.R_OK | os.W_OK)
        is_legacy_ipe = model.kind == "ipe"
        cmd: list[str] = [
            "qemu-system-x86_64",
            "-name",
            f"hcl-{spec.name}",
            "-M",
            "pc,hpet=off" if is_legacy_ipe else "pc",
            "-m",
            str(ram_mb),
            "-display",
            "none",
        ]
        if kvm_ok:
            cmd.extend(["-enable-kvm", "-cpu", "kvm32" if is_legacy_ipe else "host"])
        elif is_legacy_ipe:
            cmd.extend(["-cpu", "qemu32"])

        node_disk_dir = self.nodes_dir / spec.name
        ver_qcow_name = Path(model.image_name).with_suffix(".qcow2").name
        ver_base = self.paths.images_dir / ver_qcow_name

        if model.kind == "ipe":
            kdir = self.paths.kernels_dir / model.image_name
            bz = kdir / "bzImage"
            initrd = kdir / "initrd.gz"
            cmdline = (kdir / "cmdline.txt").read_text(encoding="utf-8").strip()
            # Comware's 32-bit 2.6 kernel suffers 32s swapper soft-lockups on KVM HPET/TSC
            for extra in ("nohpet", "notsc", "clocksource=acpi_pm"):
                if extra not in cmdline.split():
                    cmdline = f"{cmdline} {extra}".strip()

            boot_ov = node_disk_dir / "boot.qcow2"
            ver_ov = node_disk_dir / "ver.qcow2"
            init_ov = node_disk_dir / "init.qcow2"
            self._ensure_overlay(self.paths.images_dir / "boot.qcow2", boot_ov)
            self._ensure_overlay(ver_base, ver_ov)
            self._ensure_overlay(self.paths.images_dir / "init.qcow2", init_ov)

            specs = get_interfaces_for_model(model, self.resolver.sections)
            if_serial = _escape_smbios_val(encode_dmi_serial(specs))
            nid_hex = f"{spec.node_id:02x}"
            prod_str = (
                f"id={spec.node_id} type={model.type_code} slot={model.slot_id} "
                f"dev={model.device_id} macAddr=00-e0-{nid_hex}-02-12-34"
            )
            cmd.extend(
                [
                    "-kernel",
                    str(bz),
                    "-initrd",
                    str(initrd),
                    "-append",
                    cmdline,
                    "-smbios",
                    "type=0,vendor=innotek GmbH,version=VirtualBox",
                    "-smbios",
                    f"type=1,manufacturer=innotek GmbH,product=VirtualBox,uuid={_deterministic_uuid(spec.name, spec.node_id)}",
                    "-smbios",
                    f"type=2,manufacturer=Oracle Corporation,product={prod_str},version=mem={ram_mb},serial={if_serial}",
                    "-smbios",
                    f"type=3,serial={model.chassis_serial}",
                    "-drive",
                    f"file={boot_ov},if=ide,index=0,media=disk,format=qcow2",
                    "-drive",
                    f"file={ver_ov},if=ide,index=1,media=disk,format=qcow2",
                    "-drive",
                    f"file={init_ov},if=ide,index=2,media=disk,format=qcow2",
                    "-serial",
                    "null",
                    "-serial",
                    f"tcp:127.0.0.1:{con_port},server,nowait",
                    "-netdev",
                    f"dgram,id=nic0,local.type=inet,local.host=127.0.0.1,local.port={vm_ifmap_port},remote.type=inet,remote.host=127.0.0.1,remote.port={ctl_ifmap_port}",
                    "-device",
                    f"pcnet,netdev=nic0,mac=00:e0:{nid_hex}:00:12:34,romfile=",
                ]
            )
        elif model.kind == "alpine_virt":
            kdir = self.paths.kernels_dir / model.image_name
            vmlinuz = kdir / "vmlinuz-virt"
            initramfs = kdir / "initramfs-virt"
            cmdline = (kdir / "cmdline.txt").read_text(encoding="utf-8").strip()
            disk_ov = node_disk_dir / "disk0.qcow2"
            self._ensure_overlay(ver_base, disk_ov)
            cmd.extend(
                [
                    "-kernel",
                    str(vmlinuz),
                    "-initrd",
                    str(initramfs),
                    "-append",
                    cmdline,
                    "-drive",
                    f"file={disk_ov},if=ide,index=0,media=disk,format=qcow2",
                    "-serial",
                    f"tcp:127.0.0.1:{con_port},server,nowait",
                ]
            )
        elif model.kind == "linux_ide":
            disk_ov = node_disk_dir / "disk0.qcow2"
            self._ensure_overlay(ver_base, disk_ov)
            cmd.extend(
                [
                    "-drive",
                    f"file={disk_ov},if=ide,index=0,media=disk,format=qcow2",
                    "-serial",
                    f"tcp:127.0.0.1:{con_port},server,nowait",
                ]
            )
        else:
            raise ValueError(f"Unsupported QEMU model kind: {model.kind}")

        nid_hex = f"{spec.node_id:02x}"
        for ep in data_eps:
            mac = f"00:e0:{nid_hex}:{ep.nicid:02x}:12:34"
            nd_id = f"dnic{ep.nicid}"
            cmd.extend(
                [
                    "-netdev",
                    f"dgram,id={nd_id},local.type=inet,local.host=127.0.0.1,local.port={ep.vm_port},remote.type=inet,remote.host=127.0.0.1,remote.port={ep.sw_port}",
                    "-device",
                    f"{model.nic_model},netdev={nd_id},mac={mac},romfile=",
                ]
            )

        return cmd

    def stop_node(self, node_name: str) -> None:
        """Stop one running node cleanly and unregister its fabric endpoints."""
        with self._lock:
            rn = self._running.pop(node_name, None)
            self.fabric.unregister_node(node_name)
        if rn is None:
            return
        if rn.console_hub is not None:
            rn.console_hub.stop()
        if rn.proc is not None and rn.proc.poll() is None:
            try:
                os.killpg(rn.proc.pid, signal.SIGTERM)
                rn.proc.wait(timeout=3.0)
            except Exception:
                try:
                    os.killpg(rn.proc.pid, signal.SIGKILL)
                    rn.proc.wait(timeout=2.0)
                except Exception:
                    pass
        self._emit(f"Stopped {node_name}")

    def wipe_node(self, node_name: str) -> None:
        """Stop node and delete persistent disk overlays (factory reset)."""
        self.stop_node(node_name)
        import shutil
        shutil.rmtree(self.nodes_dir / node_name, ignore_errors=True)
        self._emit(f"Reset disks for {node_name}")

    def start_all(self, only: list[str] | None = None) -> None:
        """Start all (or selected) topology nodes."""
        targets = only or [n.name for n in self.topology.nodes]
        for name in targets:
            self.start_node(name)

    def stop_all(self) -> None:
        """Stop all running VMs, control server, and switch fabric."""
        with self._lock:
            names = list(self._running.keys())
        for name in names:
            self.stop_node(name)
        self._ctl_stop.set()
        if self._ctl_thread is not None and self._ctl_thread is not threading.current_thread():
            self._ctl_thread.join(timeout=1.5)
            self._ctl_thread = None
        if self._ctl_sock is not None:
            try:
                self._ctl_sock.close()
            except Exception:
                pass
            self._ctl_sock = None
        (self.run_dir / "ctl.sock").unlink(missing_ok=True)
        self.fabric.stop()

    def connect_nodes(self, a_node: str, a_ifno: int, b_node: str, b_ifno: int) -> LinkSpec:
        """Add link to topology and hot-plug it in the running fabric."""
        lk = self.topology.add_link(a_node, a_ifno, b_node, b_ifno)
        self.fabric.connect_wire(a_node, a_ifno, b_node, b_ifno)
        self._emit(f"Connected {a_node}#{a_ifno} <-> {b_node}#{b_ifno}")
        return lk

    def disconnect_link(self, link_id: str) -> LinkSpec:
        """Remove link from topology and send IFMAP link-down notification."""
        lk = self.topology.remove_link(link_id)
        self.fabric.disconnect_wire(lk.a_node, lk.a_ifno, lk.b_node, lk.b_ifno)
        self._emit(f"Disconnected {lk.id} ({lk.a_node}#{lk.a_ifno} <-> {lk.b_node}#{lk.b_ifno})")
        return lk

    def start_capture(self, node_name: str, ifno: int, out_path: str | Path | None = None) -> Path:
        """Begin writing `.pcap` frames for `(node_name, ifno)`."""
        if out_path is None:
            ts = time.strftime("%Y%m%d_%H%M%S")
            target = self.captures_dir / f"{node_name}_if{ifno}_{ts}.pcap"
        else:
            target = Path(out_path).resolve()
        self.fabric.start_capture(node_name, ifno, target)
        self._emit(f"Capture started: {node_name}#{ifno} -> {target.name}")
        return target

    def stop_capture(self, node_name: str, ifno: int, path: str | Path | None = None) -> int:
        """Stop capturing `.pcap` on `(node_name, ifno)`."""
        p = Path(path).resolve() if path else None
        cnt = self.fabric.stop_capture(node_name, ifno, p)
        if cnt:
            self._emit(f"Capture stopped on {node_name}#{ifno}")
        return cnt

    def get_console_hub(self, node_name: str) -> SerialConsoleHub | None:
        """Return SerialConsoleHub for `node_name` if running."""
        with self._lock:
            rn = self._running.get(node_name)
            return rn.console_hub if rn else None

    def capture_status(self) -> list[dict[str, Any]]:
        """Return active capture metadata."""
        return [
            {"node": n, "ifno": ifno, "path": str(p), "packets": cnt}
            for n, ifno, p, cnt in self.fabric.active_captures()
        ]

    def status(self) -> list[dict[str, Any]]:
        """Return status list for every node in topology."""
        rows = []
        for spec in self.topology.nodes:
            running = self.is_running(spec.name)
            rn = self._running.get(spec.name)
            rows.append(
                {
                    "name": spec.name,
                    "model": spec.model,
                    "node_id": spec.node_id,
                    "state": "running" if running else "stopped",
                    "pid": rn.proc.pid if (running and rn and rn.proc) else None,
                    "console_port": rn.console_port if (running and rn) else None,
                    "ram_mb": spec.ram_mb or get_model(spec.model).ram_mb,
                }
            )
        return rows
