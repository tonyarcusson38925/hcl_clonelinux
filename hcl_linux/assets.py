"""Asset extraction from HCL_v5.10.4-Setup.zip -> qcow2, kernels, configs, and SVG/PNG icons."""

from dataclasses import dataclass
import json
from pathlib import Path
import re
import shutil
import struct
import subprocess
import tempfile
import zlib

from hcl_linux.app_icon import ensure_app_icons
from hcl_linux.config import AssetPaths, SETUP_EXE_NAME
from hcl_linux.models import DEVICE_MODELS


IPE_SECTION_STRIDE = 24
IPE_DATA_BASE_OFFSET = 0x154


def strip_ipe_gz(data: bytes) -> bytes:
    """Strip H3C trailing signature bytes past concatenated gzip streams.

    Linux initramfs unpack_to_rootfs() fails on non-zero trailing garbage in sec[1].
    """
    pos = 0
    total = len(data)
    while pos < total and data[pos : pos + 2] == b"\x1f\x8b":
        dec = zlib.decompressobj(16 + zlib.MAX_WBITS)
        dec.decompress(memoryview(data)[pos:])
        consumed = total - pos - len(dec.unused_data)
        if consumed <= 0:
            break
        pos += consumed
    return data[:pos] if pos > 0 else data


def extract_ipe_components(ipe_bytes: bytes) -> tuple[bytes, bytes, str]:
    """Parse simware.ipe header (3x24B descriptors @0x20) -> (bzImage, clean_initrd, cmdline)."""
    secs = [struct.unpack_from("<6I", ipe_bytes, 0x20 + idx * IPE_SECTION_STRIDE) for idx in range(3)]
    kernel = ipe_bytes[secs[0][1] + IPE_DATA_BASE_OFFSET : secs[0][1] + IPE_DATA_BASE_OFFSET + secs[0][2]]
    initrd_raw = ipe_bytes[secs[1][1] + IPE_DATA_BASE_OFFSET : secs[1][1] + IPE_DATA_BASE_OFFSET + secs[1][2]]
    cmdline_raw = ipe_bytes[secs[2][1] + IPE_DATA_BASE_OFFSET : secs[2][1] + IPE_DATA_BASE_OFFSET + secs[2][2]]
    cmdline = cmdline_raw.decode("latin1", "replace").strip("\x00\r\n ")
    if "quiet" not in cmdline.split():
        cmdline = f"{cmdline} quiet".strip()
    return kernel, strip_ipe_gz(initrd_raw), cmdline


def _parse_qt_name_entry(buf: bytes, offset: int) -> tuple[str, int] | None:
    """Decode one Qt RCC name table entry at `offset` -> (name, next_offset)."""
    if offset < 0 or offset + 6 > len(buf):
        return None
    clen = struct.unpack_from(">H", buf, offset)[0]
    if clen == 0 or clen > 200 or offset + 6 + clen * 2 > len(buf):
        return None
    try:
        name = buf[offset + 6 : offset + 6 + clen * 2].decode("utf-16-be")
    except UnicodeDecodeError:
        return None
    if any(ord(ch) < 32 or 0xD800 <= ord(ch) <= 0xDFFF for ch in name):
        return None
    return name, offset + 6 + clen * 2


def extract_rcc_icons(client_exe: Path, out_icons_dir: Path) -> int:
    """Dynamically locate and extract embedded Qt RCC UI assets from SimwareClient.exe."""
    blob = client_exe.read_bytes()
    marker = "router.svg".encode("utf-16-be")
    match_pos = blob.find(marker)
    if match_pos < 6:
        raise RuntimeError("Could not locate Qt resource names in SimwareClient.exe")

    # Anchor at the length prefix of `router.svg`, then scan backwards and forwards
    router_entry = match_pos - 6
    name_start = router_entry
    # Walk backwards cleanly by scanning plausible UTF-16BE name starts before router_entry
    probe = max(0, router_entry - 16384)
    while probe < router_entry:
        parsed = _parse_qt_name_entry(blob, probe)
        if parsed and parsed[0] in ("list", "workspace", "leftTools"):
            # Verify chain reaches router_entry cleanly
            cur = probe
            valid = True
            while cur < router_entry:
                step = _parse_qt_name_entry(blob, cur)
                if not step:
                    valid = False
                    break
                cur = step[1]
            if valid and cur == router_entry:
                name_start = probe
                break
        probe += 1

    names: dict[int, str] = {}
    cur = name_start
    while True:
        step = _parse_qt_name_entry(blob, cur)
        if not step:
            break
        names[cur - name_start] = step[0]
        cur = step[1]
    name_end = cur

    struct_base = blob.find(b"\x00\x00\x00\x00\x00\x02\x00\x00\x00", name_end, name_end + 4096)
    if struct_base < 0:
        raise RuntimeError("Could not locate Qt resource tree struct in SimwareClient.exe")

    entries: list[tuple[str, int, int]] = []

    def walk(node_idx: int, prefix: str) -> None:
        off = struct_base + node_idx * 14
        if off + 14 > len(blob):
            return
        name_off, flags, a, b = struct.unpack_from(">IHII", blob, off)
        nm = names.get(name_off, "")
        rel = f"{prefix}/{nm}" if prefix else nm
        if flags & 2:
            for child in range(a):
                walk(b + child, rel)
        else:
            # Strip synthetic root folder ("list/") if present
            clean_rel = rel.split("/", 1)[1] if rel.startswith("list/") else rel
            entries.append((clean_rel, flags, b))

    walk(0, "")
    if not entries:
        raise RuntimeError("Qt resource struct traversal yielded zero entries")

    # Locate data_base dynamically using uncompressed SVG or PNG markers in the preceding 8 MB
    search_lo = max(0, name_start - 8 * 1024 * 1024)
    sample_pngs = [e for e in entries if not (e[1] & 1) and e[0].endswith(".png")]
    data_base: int | None = None
    for png_m in re.finditer(rb"\x89PNG\r\n\x1a\n", blob[search_lo:name_start]):
        hdr_off = search_lo + png_m.start() - 4
        if hdr_off < 0:
            continue
        for _, _, b_off in sample_pngs:
            cand = hdr_off - b_off
            if cand < 0:
                continue
            valid_hits = 0
            for _, flg2, b2 in entries[:30]:
                if cand + b2 + 4 > name_start:
                    continue
                sz = struct.unpack_from(">I", blob, cand + b2)[0]
                if 8 <= sz <= 2_000_000:
                    valid_hits += 1
            if valid_hits >= min(20, len(entries)):
                data_base = cand
                break
        if data_base is not None:
            break

    if data_base is None:
        raise RuntimeError("Could not resolve Qt resource data base offset")

    written = 0
    for rel_path, flags, b_off in entries:
        if not rel_path or ".." in Path(rel_path).parts:
            continue
        sz = struct.unpack_from(">I", blob, data_base + b_off)[0]
        raw = blob[data_base + b_off + 4 : data_base + b_off + 4 + sz]
        if flags & 1:
            try:
                raw = zlib.decompress(raw[4:])
            except zlib.error:
                continue
        dst = out_icons_dir / rel_path
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_bytes(raw)
        written += 1

    return written


def _run_7z(args: list[str]) -> None:
    res = subprocess.run(["7z", *args], capture_output=True, text=True)
    if res.returncode != 0:
        raise RuntimeError(f"7z failed ({' '.join(args)}): {res.stderr or res.stdout}")


def _convert_to_qcow2(src_path: Path, dst_path: Path, fmt: str) -> None:
    dst_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_dst = dst_path.with_suffix(".qcow2.tmp")
    if tmp_dst.exists():
        tmp_dst.unlink()
    subprocess.run(
        ["qemu-img", "convert", "-q", "-c", "-f", fmt, "-O", "qcow2", str(src_path), str(tmp_dst)],
        check=True,
    )
    tmp_dst.replace(dst_path)


def _disk_format_for(path: Path) -> str:
    return "vdi" if path.suffix.lower() == ".vdi" else "vmdk"


@dataclass
class AssetSummary:
    """Result summary produced after asset initialization."""

    images_count: int
    kernels_count: int
    configs_count: int
    icons_count: int


def initialize_assets(
    paths: AssetPaths,
    source_app_dir: Path | None = None,
    force: bool = False,
) -> AssetSummary:
    """Extract HCL images, kernels, default configs, deviceInfo.ini, and icons into workspace/assets/."""
    if not force and paths.manifest_json.exists():
        data = json.loads(paths.manifest_json.read_text(encoding="utf-8"))
        if _assets_complete(paths):
            ensure_app_icons(paths)
            return AssetSummary(**data["counts"])

    for d in (paths.assets_dir, paths.images_dir, paths.kernels_dir, paths.configs_dir, paths.icons_dir, paths.meta_dir):
        d.mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory(prefix="hcl_extract_") as tmp_str:
        tmp_dir = Path(tmp_str)
        if source_app_dir is not None:
            app_dir = source_app_dir.resolve()
        else:
            if not paths.setup_zip.exists():
                raise FileNotFoundError(f"Setup zip not found: {paths.setup_zip}")
            _run_7z(["e", "-y", f"-o{tmp_dir}", str(paths.setup_zip), SETUP_EXE_NAME])
            setup_exe = tmp_dir / SETUP_EXE_NAME
            app_dir = tmp_dir / "app"
            app_dir.mkdir()
            _run_7z(
                [
                    "x",
                    "-y",
                    f"-o{app_dir}",
                    str(setup_exe),
                    "deviceInfo.ini",
                    "devicecfgs",
                    "resource/boot.vdi",
                    "resource/init.vdi",
                    "version",
                    "ui",
                    "SimwareClient.exe",
                ]
            )
            setup_exe.unlink(missing_ok=True)

        shutil.copy2(app_dir / "deviceInfo.ini", paths.device_info_ini)

        cfg_count = 0
        for cfg_file in sorted((app_dir / "devicecfgs").glob("*")):
            if cfg_file.is_file():
                shutil.copy2(cfg_file, paths.configs_dir / cfg_file.name)
                cfg_count += 1

        ui_src = app_dir / "ui"
        if ui_src.exists():
            shutil.copytree(ui_src, paths.icons_dir / "ui", dirs_exist_ok=True)

        icons_count = extract_rcc_icons(app_dir / "SimwareClient.exe", paths.icons_dir)

        images_count = 0
        kernels_count = 0

        # Base system disks
        for base_vdi in ("boot.vdi", "init.vdi"):
            src = app_dir / "resource" / base_vdi
            dst = paths.images_dir / base_vdi.replace(".vdi", ".qcow2")
            if force or not dst.exists():
                _convert_to_qcow2(src, dst, "vdi")
            images_count += 1

        # Unique disk images referenced by DEVICE_MODELS
        seen_images: set[str] = set()
        for model in DEVICE_MODELS:
            if not model.image_name or model.image_name in seen_images:
                continue
            seen_images.add(model.image_name)
            src_img = app_dir / "version" / model.image_name
            if not src_img.exists():
                continue
            qcow_name = Path(model.image_name).with_suffix(".qcow2").name
            dst_qcow = paths.images_dir / qcow_name
            if force or not dst_qcow.exists():
                _convert_to_qcow2(src_img, dst_qcow, _disk_format_for(src_img))
            images_count += 1

            kdir = paths.kernels_dir / model.image_name
            kdir.mkdir(parents=True, exist_ok=True)
            if model.kind == "ipe":
                bz_p, init_p, cmd_p = kdir / "bzImage", kdir / "initrd.gz", kdir / "cmdline.txt"
                if force or not (bz_p.exists() and init_p.exists() and cmd_p.exists()):
                    raw_img = tmp_dir / f"{model.image_name}.raw"
                    subprocess.run(
                        ["qemu-img", "convert", "-q", "-f", _disk_format_for(src_img), "-O", "raw", str(src_img), str(raw_img)],
                        check=True,
                    )
                    ipe_tmp = tmp_dir / "ipe_out"
                    shutil.rmtree(ipe_tmp, ignore_errors=True)
                    ipe_tmp.mkdir()
                    _run_7z(["e", "-y", f"-o{ipe_tmp}", str(raw_img), "simware.ipe"])
                    raw_img.unlink(missing_ok=True)
                    bz, initrd_clean, cmdline = extract_ipe_components((ipe_tmp / "simware.ipe").read_bytes())
                    bz_p.write_bytes(bz)
                    init_p.write_bytes(initrd_clean)
                    cmd_p.write_text(cmdline, encoding="utf-8")
                    shutil.rmtree(ipe_tmp, ignore_errors=True)
                kernels_count += 1
            elif model.kind == "alpine_virt":
                vml_p, init_p, cmd_p = kdir / "vmlinuz-virt", kdir / "initramfs-virt", kdir / "cmdline.txt"
                if force or not (vml_p.exists() and init_p.exists() and cmd_p.exists()):
                    srv_tmp = tmp_dir / "srv_boot"
                    srv_tmp.mkdir(exist_ok=True)
                    _run_7z(["e", "-y", f"-o{srv_tmp}", str(src_img), "0.img"])
                    part0 = srv_tmp / "0.img"
                    _run_7z(["e", "-y", f"-o{srv_tmp}", str(part0), "vmlinuz-virt", "initramfs-virt", "extlinux.conf"])
                    ext_txt = (srv_tmp / "extlinux.conf").read_text(encoding="utf-8", errors="replace")
                    m = re.search(r"APPEND\s+(.+)", ext_txt)
                    append = (m.group(1).strip() if m else "root=/dev/sda2 modules=sd-mod,ext4 quiet rootfstype=ext4")
                    if "console=ttyS0" not in append:
                        append = f"{append} console=ttyS0"
                    shutil.copy2(srv_tmp / "vmlinuz-virt", vml_p)
                    shutil.copy2(srv_tmp / "initramfs-virt", init_p)
                    cmd_p.write_text(append, encoding="utf-8")
                kernels_count += 1

    ensure_app_icons(paths)
    counts = {
        "images_count": images_count,
        "kernels_count": kernels_count,
        "configs_count": cfg_count,
        "icons_count": icons_count,
    }
    paths.manifest_json.write_text(json.dumps({"version": 1, "counts": counts}, indent=2), encoding="utf-8")
    return AssetSummary(**counts)


def _assets_complete(paths: AssetPaths) -> bool:
    """Verify minimum extracted asset set exists on disk."""
    if not (paths.device_info_ini.exists() and (paths.images_dir / "boot.qcow2").exists() and (paths.images_dir / "init.qcow2").exists()):
        return False
    return (paths.kernels_dir / "msr36_b75.vmdk" / "bzImage").exists() and (paths.icons_dir / "workspace" / "normal" / "router.svg").exists()
