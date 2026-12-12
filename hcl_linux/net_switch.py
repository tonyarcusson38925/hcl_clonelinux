"""Userspace UDP virtual switch, IFMAP link state server, and PCAP writer."""

from dataclasses import dataclass, field
from pathlib import Path
import selectors
import socket
import struct
import threading
import time
from typing import Callable


PCAP_GLOBAL_HEADER = struct.pack("<IHHiIII", 0xA1B2C3D4, 2, 4, 0, 0, 65535, 1)


def _pad_frame(frame: bytes) -> bytes:
    """Pad Ethernet frames below 60 bytes so Comware pcnet32_poll does not drop runts."""
    return frame if len(frame) >= 60 else frame.ljust(60, b"\x00")


def _format_ifmap_cmd(action: int, ifno: int, nicid: int, peer: int = 1) -> bytes:
    """Encode IFMAP command payload (padded >= 60B for Comware pcnet RX ring)."""
    msg = f"Action={action} IFNO={ifno} NICID={nicid} PEER={peer} DIFNO=0 DevType=0\x00".encode("ascii")
    return msg.ljust(64, b"\x00")


class PcapWriter:
    """Thread-safe libpcap packet capture file writer."""

    def __init__(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        self.path = path
        self._lock = threading.Lock()
        self._fh = path.open("wb")
        self._fh.write(PCAP_GLOBAL_HEADER)
        self._fh.flush()
        self.packet_count = 0

    def write(self, frame: bytes) -> None:
        """Append one Ethernet frame with current wall-clock timestamp."""
        now = time.time()
        sec = int(now)
        usec = int((now - sec) * 1_000_000) % 1_000_000
        hdr = struct.pack("<IIII", sec, usec, len(frame), len(frame))
        with self._lock:
            if not self._fh.closed:
                self._fh.write(hdr)
                self._fh.write(frame)
                self._fh.flush()
                self.packet_count += 1

    def close(self) -> None:
        """Close the pcap file handle cleanly."""
        with self._lock:
            if not self._fh.closed:
                self._fh.close()


@dataclass
class PortEndpoint:
    """One data NIC endpoint belonging to a running VM or virtual hub port."""

    node_name: str
    node_id: int
    ifno: int
    nicid: int  # 2..49 for Comware pcnet; 0+ for Linux e1000 / Hub
    is_comware: bool
    vm_port: int
    sw_sock: socket.socket
    sw_port: int


@dataclass
class IfmapEndpoint:
    """Control NIC 0 endpoint used to push IFMAP mappings into a Comware VM."""

    node_name: str
    node_id: int
    vm_port: int
    ctl_sock: socket.socket
    ctl_port: int
    batch_ready: bool = False


class SwitchFabric:
    """Selector-driven UDP L2 switch + Comware IFMAP controller + Hub + PCAP captures."""

    def __init__(self, on_event: Callable[[str], None] | None = None) -> None:
        self._sel = selectors.DefaultSelector()
        self._lock = threading.RLock()
        self._running = False
        self._thread: threading.Thread | None = None
        self._on_event = on_event

        # Per-node IFMap control sockets
        self._ifmap: dict[str, IfmapEndpoint] = {}
        # Data endpoints keyed by (node_name, nicid)
        self._ports_by_nicid: dict[tuple[str, int], PortEndpoint] = {}
        # Active IFNO bindings per node: (node_name, ifno) -> nicid
        self._ifno_to_nicid: dict[tuple[str, int], int] = {}
        # Point-to-point wires: (node_name, ifno) -> (peer_node, peer_ifno)
        self._wires: dict[tuple[str, int], tuple[str, int]] = {}
        # Virtual L2 Hub membership & MAC learning tables
        self._hubs: set[str] = set()
        self._hub_macs: dict[str, dict[bytes, tuple[str, int]]] = {}
        # Active captures keyed by (node_name, ifno)
        self._captures: dict[tuple[str, int], list[PcapWriter]] = {}

    def start(self) -> None:
        """Start the background UDP relay/control selector loop."""
        with self._lock:
            if self._running:
                return
            self._running = True
            self._thread = threading.Thread(target=self._loop, name="hcl-switch-fabric", daemon=True)
            self._thread.start()

    def stop(self) -> None:
        """Stop selector thread and close all sockets and capture writers."""
        with self._lock:
            self._running = False
            thread = self._thread
            self._thread = None
        if thread is not None:
            thread.join(timeout=2.0)

        with self._lock:
            for ep in self._ifmap.values():
                self._unregister_close(ep.ctl_sock)
            self._ifmap.clear()
            for pep in self._ports_by_nicid.values():
                self._unregister_close(pep.sw_sock)
            self._ports_by_nicid.clear()
            for writers in self._captures.values():
                for w in writers:
                    w.close()
            self._captures.clear()
            self._wires.clear()
            self._ifno_to_nicid.clear()
            self._hub_macs.clear()
            try:
                self._sel.close()
            except Exception:
                pass
            self._sel = selectors.DefaultSelector()

    def _unregister_close(self, sock: socket.socket) -> None:
        try:
            self._sel.unregister(sock)
        except Exception:
            pass
        try:
            sock.close()
        except Exception:
            pass

    def register_hub(self, node_name: str) -> None:
        """Mark a node as a built-in virtual L2 switch/hub."""
        with self._lock:
            self._hubs.add(node_name)
            self._hub_macs.setdefault(node_name, {})

    def unregister_node(self, node_name: str) -> None:
        """Remove all sockets and bindings for `node_name`."""
        with self._lock:
            if node_name in self._ifmap:
                ep = self._ifmap.pop(node_name)
                self._unregister_close(ep.ctl_sock)
            to_del = [k for k in self._ports_by_nicid if k[0] == node_name]
            for k in to_del:
                pep = self._ports_by_nicid.pop(k)
                self._unregister_close(pep.sw_sock)
            for k in [k for k in self._ifno_to_nicid if k[0] == node_name]:
                del self._ifno_to_nicid[k]
            self._hubs.discard(node_name)
            self._hub_macs.pop(node_name, None)

    def allocate_ifmap(self, node_name: str, node_id: int, vm_port: int, ctl_port: int = 0) -> IfmapEndpoint:
        """Bind UDP control socket for a Comware node's NIC 0."""
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.setblocking(False)
        sock.bind(("127.0.0.1", ctl_port))
        actual_port = sock.getsockname()[1]
        ep = IfmapEndpoint(
            node_name=node_name,
            node_id=node_id,
            vm_port=vm_port,
            ctl_sock=sock,
            ctl_port=actual_port,
        )
        with self._lock:
            if node_name in self._ifmap:
                self._unregister_close(self._ifmap[node_name].ctl_sock)
            self._ifmap[node_name] = ep
            self._sel.register(sock, selectors.EVENT_READ, data=("ifmap", ep))
        return ep

    def allocate_data_port(
        self,
        node_name: str,
        node_id: int,
        ifno: int,
        nicid: int,
        is_comware: bool,
        vm_port: int = 0,
    ) -> PortEndpoint:
        """Bind a switch-side UDP socket for one VM data NIC and reserve `vm_port` if 0."""
        if vm_port == 0:
            probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            probe.bind(("127.0.0.1", 0))
            vm_port = probe.getsockname()[1]
            probe.close()

        sw_sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sw_sock.setblocking(False)
        sw_sock.bind(("127.0.0.1", 0))
        sw_port = sw_sock.getsockname()[1]

        pep = PortEndpoint(
            node_name=node_name,
            node_id=node_id,
            ifno=ifno,
            nicid=nicid,
            is_comware=is_comware,
            vm_port=vm_port,
            sw_sock=sw_sock,
            sw_port=sw_port,
        )
        with self._lock:
            key = (node_name, nicid)
            if key in self._ports_by_nicid:
                self._unregister_close(self._ports_by_nicid[key].sw_sock)
            self._ports_by_nicid[key] = pep
            if ifno >= 0:
                self._ifno_to_nicid[(node_name, ifno)] = nicid
            self._sel.register(sw_sock, selectors.EVENT_READ, data=("data", pep))
        return pep

    def connect_wire(self, a_node: str, a_ifno: int, b_node: str, b_ifno: int) -> None:
        """Connect two node interfaces in the switch fabric and notify running Comware nodes."""
        with self._lock:
            self._wires[(a_node, a_ifno)] = (b_node, b_ifno)
            self._wires[(b_node, b_ifno)] = (a_node, a_ifno)
            self._push_ifmap_for_edge(a_node, a_ifno, action=1)
            self._push_ifmap_for_edge(b_node, b_ifno, action=1)

    def disconnect_wire(self, a_node: str, a_ifno: int, b_node: str, b_ifno: int) -> None:
        """Unplug a link and send Action=0 IFMAP notification."""
        with self._lock:
            self._wires.pop((a_node, a_ifno), None)
            self._wires.pop((b_node, b_ifno), None)
            self._push_ifmap_for_edge(a_node, a_ifno, action=0)
            self._push_ifmap_for_edge(b_node, b_ifno, action=0)

    def start_capture(self, node_name: str, ifno: int, pcap_path: Path) -> PcapWriter:
        """Start capturing Ethernet frames on `(node_name, ifno)` into `pcap_path`."""
        writer = PcapWriter(pcap_path)
        with self._lock:
            self._captures.setdefault((node_name, ifno), []).append(writer)
        return writer

    def stop_capture(self, node_name: str, ifno: int, pcap_path: Path | None = None) -> int:
        """Stop matching capture writers on `(node_name, ifno)`. Returns closed count."""
        closed = 0
        with self._lock:
            key = (node_name, ifno)
            writers = self._captures.get(key, [])
            keep: list[PcapWriter] = []
            for w in writers:
                if pcap_path is None or w.path.resolve() == pcap_path.resolve():
                    w.close()
                    closed += 1
                else:
                    keep.append(w)
            if keep:
                self._captures[key] = keep
            else:
                self._captures.pop(key, None)
        return closed

    def active_captures(self) -> list[tuple[str, int, Path, int]]:
        """List `(node_name, ifno, path, packet_count)` for active captures."""
        with self._lock:
            out = []
            for (node, ifno), writers in self._captures.items():
                for w in writers:
                    out.append((node, ifno, w.path, w.packet_count))
            return out

    def _assign_nicid_for_ifno(self, node_name: str, ifno: int) -> int | None:
        """Return mapped nicid for `ifno`, or assign an unused spare PortEndpoint dynamically."""
        existing = self._ifno_to_nicid.get((node_name, ifno))
        if existing is not None:
            return existing
        used_nicids = {
            nic
            for (n, _), nic in self._ifno_to_nicid.items()
            if n == node_name
        }
        candidates = sorted(
            pep.nicid
            for (n, _), pep in self._ports_by_nicid.items()
            if n == node_name and pep.nicid not in used_nicids
        )
        if not candidates:
            return None
        nicid = candidates[0]
        self._ports_by_nicid[(node_name, nicid)].ifno = ifno
        self._ifno_to_nicid[(node_name, ifno)] = nicid
        return nicid

    def _push_ifmap_for_edge(self, node_name: str, ifno: int, action: int) -> None:
        ep = self._ifmap.get(node_name)
        if ep is None or not ep.batch_ready:
            return
        nicid = self._assign_nicid_for_ifno(node_name, ifno)
        if nicid is None:
            return
        pkt = _format_ifmap_cmd(action=action, ifno=ifno, nicid=nicid, peer=1 if action == 1 else 0)
        try:
            ep.ctl_sock.sendto(pkt, ("127.0.0.1", ep.vm_port))
        except OSError:
            pass

    def _push_all_links_for_node(self, ep: IfmapEndpoint) -> None:
        with self._lock:
            for (node, ifno) in list(self._wires):
                if node == ep.node_name:
                    nicid = self._assign_nicid_for_ifno(node, ifno)
                    if nicid is None:
                        continue
                    pkt = _format_ifmap_cmd(action=1, ifno=ifno, nicid=nicid, peer=1)
                    try:
                        ep.ctl_sock.sendto(pkt, ("127.0.0.1", ep.vm_port))
                    except OSError:
                        pass

    def _record_capture(self, node_name: str, ifno: int, frame: bytes) -> None:
        for w in self._captures.get((node_name, ifno), ()):
            w.write(frame)

    def _forward_to_port(self, target_node: str, target_ifno: int, frame: bytes, visited: set[str]) -> None:
        if target_node in self._hubs:
            if target_node in visited:
                return
            self._record_capture(target_node, target_ifno, frame)
            self._hub_forward(target_node, target_ifno, frame, visited | {target_node})
            return

        nicid = self._ifno_to_nicid.get((target_node, target_ifno))
        if nicid is None:
            return
        pep = self._ports_by_nicid.get((target_node, nicid))
        if pep is None:
            return
        out_frame = _pad_frame(frame) if pep.is_comware else frame
        self._record_capture(target_node, target_ifno, out_frame)
        try:
            pep.sw_sock.sendto(out_frame, ("127.0.0.1", pep.vm_port))
        except OSError:
            pass

    def _hub_forward(self, hub_name: str, ingress_ifno: int, frame: bytes, visited: set[str]) -> None:
        if len(frame) < 14:
            return
        dst_mac = frame[0:6]
        src_mac = frame[6:12]
        mac_tbl = self._hub_macs.setdefault(hub_name, {})
        mac_tbl[src_mac] = (hub_name, ingress_ifno)

        # Unicast known destination (non-multicast) vs flood
        is_mcast = bool(dst_mac[0] & 0x01)
        if not is_mcast and dst_mac in mac_tbl:
            _, out_ifno = mac_tbl[dst_mac]
            if out_ifno != ingress_ifno:
                peer = self._wires.get((hub_name, out_ifno))
                if peer:
                    self._record_capture(hub_name, out_ifno, frame)
                    self._forward_to_port(peer[0], peer[1], frame, visited)
                return

        for (node, ifno), peer in list(self._wires.items()):
            if node == hub_name and ifno != ingress_ifno:
                self._record_capture(hub_name, ifno, frame)
                self._forward_to_port(peer[0], peer[1], frame, visited)

    def _loop(self) -> None:
        while self._running:
            try:
                events = self._sel.select(timeout=0.05)
            except Exception:
                break
            for key, _ in events:
                kind, obj = key.data
                try:
                    pkt, _ = key.fileobj.recvfrom(65536)
                except OSError:
                    continue
                if kind == "ifmap":
                    ep: IfmapEndpoint = obj
                    if b"Request Batch" in pkt:
                        ep.batch_ready = True
                        self._push_all_links_for_node(ep)
                        if self._on_event:
                            self._on_event(f"{ep.node_name}: IFMAP link table synchronized")
                elif kind == "data":
                    pep: PortEndpoint = obj
                    with self._lock:
                        src_ifno = pep.ifno
                        if src_ifno < 0:
                            continue
                        self._record_capture(pep.node_name, src_ifno, pkt)
                        peer = self._wires.get((pep.node_name, src_ifno))
                        if peer is not None:
                            self._forward_to_port(peer[0], peer[1], pkt, {pep.node_name})
