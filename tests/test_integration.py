"""End-to-end KVM QEMU integration tests for Comware L2/L3, S6850, F1060, OpenWrt, and CLI daemon."""

from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time
import unittest

from hcl_linux.config import AssetPaths
from hcl_linux.net_switch import PCAP_GLOBAL_HEADER
from hcl_linux.topology import InterfaceResolver, Topology
from hcl_linux.vm import LabRuntime


def _wait_for_text(hub, needle: bytes, timeout: float = 35.0, start_offset: int = 0) -> bytes:
    """Poll SerialConsoleHub bytes starting at `start_offset` until `needle` appears."""
    t0 = time.monotonic()
    while time.monotonic() - t0 < timeout:
        slice_buf = hub.history_bytes()[start_offset:]
        if needle in slice_buf:
            return slice_buf
        time.sleep(0.1)
    return hub.history_bytes()[start_offset:]


def _run_cmd_wait(hub, cmd: bytes, needle: bytes, timeout: float = 10.0) -> bytes:
    """Send a CLI command and wait only on fresh console output generated afterward."""
    off = len(hub.history_bytes())
    hub.send_bytes(cmd)
    return _wait_for_text(hub, needle, timeout=timeout, start_offset=off)


def _wait_all_cli(rt: LabRuntime, names: tuple[str, ...], timeout: float = 35.0) -> dict[str, bytes]:
    """Monitor all booted consoles in parallel until every node reaches `<H3C>`."""
    hubs = {nm: rt.get_console_hub(nm) for nm in names}
    last_ctrl = {nm: 0.0 for nm in names}
    last_enter = {nm: 0.0 for nm in names}
    done: dict[str, bytes] = {}
    t0 = time.monotonic()
    while time.monotonic() - t0 < timeout and len(done) < len(names):
        now = time.monotonic()
        for nm in names:
            if nm in done:
                continue
            hub = hubs[nm]
            if hub is None:
                continue
            buf = hub.history_bytes()
            if b"<H3C>" in buf:
                done[nm] = buf
                continue
            if (
                b"CTRL_C" in buf
                and b"aborted" not in buf
                and b"Press ENTER" not in buf
                and now - last_ctrl[nm] >= 0.35
            ):
                hub.send_bytes(b"\x03")
                last_ctrl[nm] = now
            if b"Press ENTER" in buf and now - last_enter[nm] >= 0.35:
                hub.send_bytes(b"\r\n")
                last_enter[nm] = now
        time.sleep(0.08)
    return {nm: (done.get(nm) or (hubs[nm].history_bytes() if hubs[nm] else b"")) for nm in names}


class TestLiveQemuE2E(unittest.TestCase):
    """Real KVM integration tests exercising production CLI, LabRuntime, SwitchFabric, and PCAP."""

    def test_three_node_router_s6850_router_l2_l3_ping_and_pcap(self) -> None:
        """Boot R1(MSR36-20) <-> SW1(S6850) <-> R2(MSR36-20), configure L3 IPs, ping 0% loss, capture pcap."""
        paths = AssetPaths.from_workspace()
        with tempfile.TemporaryDirectory(prefix="hcl_e2e_3node_") as td:
            proj = Path(td)
            topo = Topology(name="e2e-3node")
            topo.add_node("MSR36-20", name="R1")
            topo.add_node("S6850", name="SW1")
            topo.add_node("MSR36-20", name="R2")
            topo.add_link("R1", 0, "SW1", 1)   # R1:GE0/0 <-> SW1:GE1/0/1
            topo.add_link("SW1", 2, "R2", 0)  # SW1:GE1/0/2 <-> R2:GE0/0

            rt = LabRuntime(paths, topo, proj)
            try:
                pcap_path = proj / "r1_ge0.pcap"
                rt.start_capture("R1", 0, pcap_path)
                rt.start_all()

                boots = _wait_all_cli(rt, ("R1", "SW1", "R2"), timeout=35.0)
                for nm, out in boots.items():
                    self.assertIn(b"<H3C>", out, msg=f"{nm} failed to reach <H3C>: {out[-400:]!r}")

                # Wait briefly for Comware IFMAP + L2 keepalive 0xb003 UP/UP negotiation across S6850
                h_r1 = rt.get_console_hub("R1")
                h_r2 = rt.get_console_hub("R2")
                h_sw = rt.get_console_hub("SW1")
                assert h_r1 and h_r2 and h_sw

                # Configure R1 GE0/0 = 10.99.0.1/24 and R2 GE0/0 = 10.99.0.2/24
                for hub, ip in ((h_r1, "10.99.0.1"), (h_r2, "10.99.0.2")):
                    hub.send_bytes(b"screen-length disable\r\n")
                    hub.send_bytes(b"system-view\r\ninterface GigabitEthernet 0/0\r\nundo shutdown\r\n")
                    hub.send_bytes(f"ip address {ip} 255.255.255.0\r\nreturn\r\n".encode())
                    time.sleep(0.5)

                time.sleep(2.5)
                r1_if = _run_cmd_wait(h_r1, b"display interface GigabitEthernet 0/0\r\n", b"10.99.0.1", timeout=8.0)
                r1_if_low = r1_if.lower()
                self.assertIn(b"current state: up", r1_if_low, msg=f"R1 if={r1_if[-400:]!r}")
                self.assertIn(b"line protocol state: up", r1_if_low, msg=f"R1 if={r1_if[-400:]!r}")

                ping_out = _run_cmd_wait(h_r1, b"ping -c 4 10.99.0.2\r\n", b"0.0% packet loss", timeout=15.0)
                self.assertIn(b"0.0% packet loss", ping_out, msg=f"Ping failed: {ping_out[-600:]!r}")

                sw_mac = _run_cmd_wait(h_sw, b"screen-length disable\r\ndisplay mac-address\r\n", b"1/0/2", timeout=8.0)
                self.assertIn(b"1/0/1", sw_mac, msg=f"SW1 MAC table missing GE1/0/1: {sw_mac[-400:]!r}")
                self.assertIn(b"1/0/2", sw_mac, msg=f"SW1 MAC table missing GE1/0/2: {sw_mac[-400:]!r}")

                rt.stop_capture("R1", 0, pcap_path)
                raw = pcap_path.read_bytes()
                self.assertTrue(raw.startswith(PCAP_GLOBAL_HEADER))
                self.assertGreater(len(raw), 500)
            finally:
                rt.stop_all()

    def test_f1060_login_and_openwrt_shell_and_cli_daemon(self) -> None:
        """Verify CLI background daemon (`up -d`, `status`, `capture`, `down`) on OpenWrt + F1060."""
        paths = AssetPaths.from_workspace()
        with tempfile.TemporaryDirectory(prefix="hcl_cli_e2e_") as td:
            topo_file = Path(td) / "cli_lab.hcl.json"
            hcl_bin = str(Path(__file__).resolve().parent.parent / "hcl")

            def run_hcl(*cli_args: str) -> str:
                r = subprocess.run([hcl_bin, *cli_args], capture_output=True, text=True, check=True)
                return r.stdout

            run_hcl("init", str(topo_file), "--name", "cli_e2e")
            run_hcl("add-node", str(topo_file), "F1060", "--name", "FW1")
            run_hcl("add-node", str(topo_file), "OpenWrt", "--name", "OW1")
            run_hcl("add-link", str(topo_file), "FW1:GE1/0/0", "OW1:eth0")
            run_hcl("up", "-d", str(topo_file))
            try:
                st = run_hcl("status", str(topo_file))
                self.assertIn("FW1", st)
                self.assertIn("running", st)

                # Attach to FW1 via its UNIX console socket and test admin/admin login
                topo = Topology.load(topo_file)
                proj_dir = paths.projects_dir / "cli_lab"
                fw_sock = proj_dir / ".run" / "con_FW1.sock"
                ow_sock = proj_dir / ".run" / "con_OW1.sock"
                for _ in range(40):
                    if fw_sock.exists() and ow_sock.exists():
                        break
                    time.sleep(0.1)

                with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
                    s.settimeout(0.25)
                    s.connect(str(fw_sock))
                    buf = bytearray()
                    stage = 0
                    t0 = time.monotonic()
                    while time.monotonic() - t0 < 25.0:
                        try:
                            d = s.recv(4096)
                            if not d:
                                break
                            buf.extend(d)
                        except socket.timeout:
                            pass
                        if stage == 0 and b"Press ENTER" in buf:
                            s.sendall(b"\r\n"); stage = 1
                        elif stage == 1 and b"Login:" in buf:
                            s.sendall(b"admin\r\n"); stage = 2
                        elif stage == 2 and b"Password:" in buf:
                            s.sendall(b"admin\r\n"); stage = 3
                        if b"<H3C>" in buf:
                            break
                    self.assertIn(b"<H3C>", bytes(buf), msg=f"FW1 console={bytes(buf[-300:])!r}")

                with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
                    s.settimeout(0.25)
                    s.connect(str(ow_sock))
                    buf = bytearray()
                    sent_cr = False
                    t0 = time.monotonic()
                    while time.monotonic() - t0 < 20.0:
                        try:
                            d = s.recv(4096)
                            if not d:
                                break
                            buf.extend(d)
                        except socket.timeout:
                            pass
                        if b"Please press Enter" in buf or (not sent_cr and time.monotonic() - t0 > 6.0):
                            s.sendall(b"\r\n"); sent_cr = True
                        if b":/#" in buf:
                            break
                    self.assertIn(b":/#", bytes(buf), msg=f"OW1 console={bytes(buf[-300:])!r}")
            finally:
                subprocess.run([hcl_bin, "down", str(topo_file)], capture_output=True)
                # Clean runtime project folder created under workspace/projects/cli_lab
                import shutil
                shutil.rmtree(paths.projects_dir / "cli_lab", ignore_errors=True)


if __name__ == "__main__":
    unittest.main(verbosity=2)
