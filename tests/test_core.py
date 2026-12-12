"""Unit tests for HCL Linux models, IPE/RCC asset extraction, topology JSON, and SwitchFabric."""

import os
from pathlib import Path
import socket
import struct
import subprocess
import tempfile
import unittest
import zlib

from hcl_linux.app_icon import (
    APP_ID,
    PNG_ICON_SIZES,
    ensure_app_icons,
    install_desktop_integration,
    uninstall_desktop_integration,
)
from hcl_linux.assets import extract_ipe_components, strip_ipe_gz
from hcl_linux.config import AssetPaths
from hcl_linux.i18n import TRANSLATIONS, load_lang_preference, save_lang_preference, tr
from hcl_linux.models import (
    encode_dmi_serial,
    get_interfaces_for_model,
    get_model,
    parse_device_info,
)
from hcl_linux.net_switch import PCAP_GLOBAL_HEADER, SwitchFabric
from hcl_linux.topology import InterfaceResolver, Topology


class TestModelsAndIPE(unittest.TestCase):
    """Verify device catalog, DMI serial encoding, and IPE section extraction."""

    def test_device_catalog_and_aliases(self) -> None:
        self.assertEqual(get_model("msr36").key, "MSR36-20")
        self.assertEqual(get_model("s6850").type_code, 2100)
        self.assertEqual(get_model("s6850").device_id, 58)
        self.assertEqual(get_model("ac").chassis_serial, "WLAN")
        self.assertEqual(get_model("ap").type_code, 1100)
        self.assertEqual(get_model("openwrt").kind, "linux_ide")
        self.assertEqual(get_model("server").kind, "alpine_virt")
        self.assertEqual(get_model("hub").kind, "hub")

    def test_device_info_and_dmi_serial(self) -> None:
        paths = AssetPaths.from_workspace()
        _, secs = parse_device_info(paths.device_info_ini)
        msr_ifs = get_interfaces_for_model(get_model("MSR36-20"), secs)
        self.assertEqual(msr_ifs[0].short_name, "GE0/0")
        self.assertEqual(msr_ifs[3].short_name, "Ser1/0")
        serial = encode_dmi_serial(msr_ifs)
        self.assertEqual([ord(c) for c in serial[:7]], [3, 3, 3, 56, 56, 56, 56])

        s6850_ifs = get_interfaces_for_model(get_model("S6850"), secs)
        self.assertEqual(s6850_ifs[0].short_name, "M-GE0/0/0")
        self.assertEqual(s6850_ifs[1].short_name, "GE1/0/1")
        self.assertEqual(s6850_ifs[53].short_name, "FGE1/0/53")

        ow_ifs = get_interfaces_for_model(get_model("OpenWrt"), secs)
        self.assertEqual([(s.ifno, s.short_name) for s in ow_ifs[:3]], [(0, "eth0"), (1, "eth1"), (2, "eth2")])

    def test_strip_ipe_gz_and_extract_components(self) -> None:
        gz = zlib.compress(b"initrd-payload", wbits=16 + zlib.MAX_WBITS)
        dirty = gz + b"\xff\xaa\xbbH3C-RSA-SIGNATURE-TRAILER"
        clean = strip_ipe_gz(dirty)
        self.assertEqual(clean, gz)
        self.assertEqual(zlib.decompress(clean, wbits=16 + zlib.MAX_WBITS), b"initrd-payload")

        # Build minimal synthetic simware.ipe (3 descriptors @ 0x20, base offset +0x154)
        k_bytes = b"BZIMAGE-TEST"
        i_bytes = dirty
        c_bytes = b"console=ttyS1 rdinit=/bin/init\x00\x00"
        buf = bytearray(0x154)
        p0, l0 = 0, len(k_bytes)
        p1, l1 = l0, len(i_bytes)
        p2, l2 = l0 + l1, len(c_bytes)
        struct.pack_into("<6I", buf, 0x20, 0, p0, l0, 0, 0, 0)
        struct.pack_into("<6I", buf, 0x38, 0, p1, l1, 0, 0, 0)
        struct.pack_into("<6I", buf, 0x50, 0, p2, l2, 0, 0, 0)
        buf.extend(k_bytes + i_bytes + c_bytes)
        k, initrd, cmd = extract_ipe_components(bytes(buf))
        self.assertEqual(k, k_bytes)
        self.assertEqual(initrd, gz)
        self.assertEqual(cmd, "console=ttyS1 rdinit=/bin/init quiet")

    def test_app_icon_generation_and_desktop_integration(self) -> None:
        paths = AssetPaths.from_workspace()
        svg_path, pngs = ensure_app_icons(paths)
        self.assertTrue(svg_path.exists())
        self.assertIn("<svg", svg_path.read_text(encoding="utf-8"))
        self.assertTrue((paths.icons_dir / "hcl-linux.svg").exists())
        self.assertEqual(len(pngs), len(PNG_ICON_SIZES))
        for p in pngs:
            self.assertTrue(p.read_bytes().startswith(b"\x89PNG"))
        self.assertTrue((paths.icons_dir / "hcl-linux.png").read_bytes().startswith(b"\x89PNG"))

        with tempfile.TemporaryDirectory() as td:
            xdg = Path(td)
            desktop, installed = install_desktop_integration(paths, data_home=xdg)
            self.assertTrue(desktop.exists())
            txt = desktop.read_text(encoding="utf-8")
            self.assertIn(f"Icon={APP_ID}", txt)
            self.assertIn(f"StartupWMClass={APP_ID}", txt)
            self.assertEqual(len(installed), 1 + len(PNG_ICON_SIZES))
            removed = uninstall_desktop_integration(data_home=xdg)
            self.assertEqual(len(removed), 1 + len(installed))
            self.assertFalse(desktop.exists())

    def test_i18n_catalog_parity_and_persistence(self) -> None:
        self.assertEqual(set(TRANSLATIONS["en"]), set(TRANSLATIONS["zh"]))
        self.assertEqual(tr("hdr.start_all", "zh"), "全部启动")
        self.assertEqual(tr("hdr.start_all", "en"), "Start All")
        self.assertIn("zh", tr("cli.lang_current", "zh", code="zh", name="简体中文"))
        with tempfile.TemporaryDirectory() as td:
            p = AssetPaths.from_workspace(Path(td))
            save_lang_preference(p, "zh")
            self.assertEqual(load_lang_preference(p), "zh")
            save_lang_preference(p, "en")
            self.assertEqual(load_lang_preference(p), "en")
            self.assertEqual(load_lang_preference(p, cli_lang="zh"), "zh")

    def test_package_lite_install_symlink_and_uninstall(self) -> None:
        from scripts.package import build_archive

        paths = AssetPaths.from_workspace()
        with tempfile.TemporaryDirectory() as td:
            td_p = Path(td)
            out_dir = td_p / "dist"
            arc, sha = build_archive(paths, out_dir=out_dir, include_assets=False, zstd_level=1)
            self.assertTrue(arc.exists() and sha.exists())

            unpack_dir = td_p / "unpack"
            unpack_dir.mkdir()
            subprocess.run(["tar", "--zstd", "-xf", str(arc), "-C", str(unpack_dir)], check=True)
            pkg_root = next(unpack_dir.iterdir())
            self.assertFalse((pkg_root / "assets" / "meta" / "prefs.json").exists())

            prefix = td_p / "prefix"
            bin_dir = td_p / "bin"
            xdg_data = td_p / "xdg"
            env = {**os.environ, "XDG_DATA_HOME": str(xdg_data)}
            subprocess.run(
                [str(pkg_root / "install.sh"), "--prefix", str(prefix), "--bin-dir", str(bin_dir)],
                env=env,
                check=True,
                capture_output=True,
                text=True,
            )
            hcl_link = bin_dir / "hcl"
            self.assertTrue(hcl_link.is_symlink())
            res = subprocess.run([str(hcl_link), "--lang", "en", "models"], cwd="/tmp", capture_output=True, text=True, check=True)
            self.assertIn("MSR36-20", res.stdout)
            self.assertTrue((xdg_data / "applications" / f"{APP_ID}.desktop").exists())

            subprocess.run(
                [str(prefix / "uninstall.sh"), "--prefix", str(prefix), "--bin-dir", str(bin_dir), "--purge"],
                env=env,
                check=True,
                capture_output=True,
                text=True,
            )
            self.assertFalse(hcl_link.exists())
            self.assertFalse(prefix.exists())
            self.assertFalse((xdg_data / "applications" / f"{APP_ID}.desktop").exists())


class TestTopologyAndFabric(unittest.TestCase):
    """Verify topology persistence, resolver aliases, UDP padding relay, Hub, and PCAP."""

    def test_topology_roundtrip_and_resolver(self) -> None:
        paths = AssetPaths.from_workspace()
        res = InterfaceResolver(paths)
        topo = Topology(name="unit-lab")
        r1 = topo.add_node("MSR36-20", name="R1", x=100, y=200)
        sw = topo.add_node("S6850", name="SW1", x=300, y=200)
        self.assertEqual(res.resolve_ifno(r1.model, "GigabitEthernet0/0").ifno, 0)
        self.assertEqual(res.resolve_ifno(r1.model, "GE0/1").ifno, 1)
        self.assertEqual(res.resolve_ifno(sw.model, "GE1/0/1").ifno, 1)
        self.assertEqual(res.resolve_ifno(sw.model, "FGE1/0/53").ifno, 53)

        lk = topo.add_link("R1", 0, "SW1", 1)
        self.assertTrue(topo.is_port_busy("R1", 0))
        with self.assertRaises(ValueError):
            topo.add_link("R1", 0, "SW1", 2)

        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "test.hcl.json"
            topo.save(p)
            loaded = Topology.load(p)
            self.assertEqual(loaded.name, "unit-lab")
            self.assertEqual(len(loaded.nodes), 2)
            self.assertEqual(loaded.links[0].id, lk.id)

    def test_switch_fabric_ifmap_padding_hub_and_pcap(self) -> None:
        fabric = SwitchFabric()
        fabric.start()
        try:
            # Emulate VM sockets
            vm_a_ctl = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            vm_a_ctl.bind(("127.0.0.1", 0))
            vm_a_ctl.settimeout(2.0)

            vm_a_data = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            vm_a_data.bind(("127.0.0.1", 0))
            vm_a_data.settimeout(2.0)

            vm_b_data = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            vm_b_data.bind(("127.0.0.1", 0))
            vm_b_data.settimeout(2.0)

            ep_ctl = fabric.allocate_ifmap("R1", 1, vm_a_ctl.getsockname()[1])
            ep_a = fabric.allocate_data_port("R1", 1, 0, 2, True, vm_a_data.getsockname()[1])
            ep_b = fabric.allocate_data_port("R2", 2, 0, 2, True, vm_b_data.getsockname()[1])
            fabric.register_hub("Hub1")
            fabric.connect_wire("R1", 0, "Hub1", 0)
            fabric.connect_wire("Hub1", 1, "R2", 0)

            with tempfile.TemporaryDirectory() as td:
                cap_path = Path(td) / "r1_ge0.pcap"
                writer = fabric.start_capture("R1", 0, cap_path)

                # Trigger Request Batch -> expect Action=1 IFNO=0 NICID=2 PEER=1 (>= 60B)
                vm_a_ctl.sendto(b"Request Batch", ("127.0.0.1", ep_ctl.ctl_port))
                msg, _ = vm_a_ctl.recvfrom(1024)
                self.assertGreaterEqual(len(msg), 60)
                self.assertTrue(msg.startswith(b"Action=1 IFNO=0 NICID=2 PEER=1"))

                # Send a 22-byte runt frame (matching Comware 0xb003 keepalive) via Hub1 -> R2
                runt = b"\xff\xff\xff\xff\xff\xff\x00\xe0\x01\x02\x12\x38\xb0\x03" + b"\x00" * 8
                self.assertEqual(len(runt), 22)
                vm_a_data.sendto(runt, ("127.0.0.1", ep_a.sw_port))
                rx_frame, _ = vm_b_data.recvfrom(1024)
                self.assertEqual(len(rx_frame), 60)
                self.assertEqual(rx_frame[:22], runt)

                fabric.stop_capture("R1", 0, cap_path)
                self.assertEqual(writer.packet_count, 1)
                raw_pcap = cap_path.read_bytes()
                self.assertTrue(raw_pcap.startswith(PCAP_GLOBAL_HEADER))
                self.assertGreater(len(raw_pcap), len(PCAP_GLOBAL_HEADER) + 16)

            vm_a_ctl.close()
            vm_a_data.close()
            vm_b_data.close()
        finally:
            fabric.stop()


if __name__ == "__main__":
    unittest.main(verbosity=2)
