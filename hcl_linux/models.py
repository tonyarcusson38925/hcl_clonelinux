"""Device catalog, deviceInfo.ini interface parser, and SMBIOS helpers."""

from dataclasses import dataclass
from pathlib import Path
import re


@dataclass(frozen=True)
class InterfaceSpec:
    """One virtual interface entry parsed from deviceInfo.ini."""

    ifno: int
    name: str
    short_name: str
    phy_name: str
    phy_value: int


@dataclass(frozen=True)
class DeviceModel:
    """Hardware/VM specification for one supported HCL device model."""

    key: str
    display_name: str
    category: str
    kind: str  # "ipe" | "linux_ide" | "alpine_virt" | "hub"
    image_name: str
    ini_section: str
    ram_mb: int
    device_id: int = 0
    type_code: int = 1100
    slot_id: int = 0
    chassis_serial: str = "None"
    nic_model: str = "pcnet"
    serial_index: int = 1  # 1 => ttyS1 (COM2, Comware), 0 => ttyS0 (COM1, Linux)
    icon_name: str = "router"
    default_ports: int = 6
    default_login: str = ""
    description: str = ""


# Exact verified launch parameters reverse-engineered from HCL v5.10.4
DEVICE_MODELS: tuple[DeviceModel, ...] = (
    DeviceModel(
        key="MSR36-20",
        display_name="MSR36-20",
        category="Router",
        kind="ipe",
        image_name="msr36_b75.vmdk",
        ini_section="MSR36",
        ram_mb=384,
        device_id=36,
        type_code=1100,
        slot_id=0,
        chassis_serial="None",
        nic_model="pcnet",
        serial_index=1,
        icon_name="router",
        description="H3C MSR36-20 Comware V7 router",
    ),
    DeviceModel(
        key="VSR-88",
        display_name="VSR-88",
        category="Router",
        kind="ipe",
        image_name="vsr-88_b75.vmdk",
        ini_section="MSR36",
        ram_mb=512,
        device_id=0,
        type_code=1100,
        slot_id=0,
        chassis_serial="None",
        nic_model="pcnet",
        serial_index=1,
        icon_name="router",
        description="H3C VSR-88 high-end Comware V7 router",
    ),
    DeviceModel(
        key="S5820V2-54QS-GE",
        display_name="S5820V2-54QS-GE",
        category="Switch",
        kind="ipe",
        image_name="s5800_b75.vmdk",
        ini_section="S5800",
        ram_mb=384,
        device_id=0,
        type_code=1100,
        slot_id=0,
        chassis_serial="None",
        nic_model="pcnet",
        serial_index=1,
        icon_name="switch",
        description="H3C S5820V2-54QS-GE L2/L3 switch",
    ),
    DeviceModel(
        key="S6850",
        display_name="S6850",
        category="Switch",
        kind="ipe",
        image_name="s6850_b70.vmdk",
        ini_section="S5800",
        ram_mb=512,
        device_id=58,
        type_code=2100,
        slot_id=1,
        chassis_serial="None",
        nic_model="pcnet",
        serial_index=1,
        icon_name="switch",
        description="H3C S6850 data center switch (MPU mode)",
    ),
    DeviceModel(
        key="F1060",
        display_name="F1060",
        category="Firewall",
        kind="ipe",
        image_name="f1060_fw_b64.vmdk",
        ini_section="F1060",
        ram_mb=512,
        device_id=0,
        type_code=1100,
        slot_id=0,
        chassis_serial="None",
        nic_model="pcnet",
        serial_index=1,
        icon_name="firewall",
        default_login="admin / admin",
        description="H3C SecPath F1060 firewall",
    ),
    DeviceModel(
        key="F1090",
        display_name="F1090",
        category="Firewall",
        kind="ipe",
        image_name="f1090_fw_b64.vmdk",
        ini_section="F1060",
        ram_mb=512,
        device_id=0,
        type_code=1100,
        slot_id=0,
        chassis_serial="None",
        nic_model="pcnet",
        serial_index=1,
        icon_name="firewall",
        description="H3C SecPath F1090 firewall",
    ),
    DeviceModel(
        key="AC",
        display_name="WX5540H AC",
        category="WLAN",
        kind="ipe",
        image_name="ac.vmdk",
        ini_section="AC",
        ram_mb=768,
        device_id=5540,
        type_code=2100,
        slot_id=0,
        chassis_serial="WLAN",
        nic_model="pcnet",
        serial_index=1,
        icon_name="ac",
        description="H3C WX5540H wireless controller (MPU mode)",
    ),
    DeviceModel(
        key="AP",
        display_name="WA6320 AP",
        category="WLAN",
        kind="ipe",
        image_name="ap.vmdk",
        ini_section="AP",
        ram_mb=768,
        device_id=4320,
        type_code=1100,
        slot_id=0,
        chassis_serial="WLAN",
        nic_model="pcnet",
        serial_index=1,
        icon_name="ap",
        description="H3C WA6320 Fit AP",
    ),
    DeviceModel(
        key="PC",
        display_name="PC",
        category="Terminal",
        kind="ipe",
        image_name="pc.vmdk",
        ini_section="PC",
        ram_mb=384,
        device_id=0,
        type_code=1100,
        slot_id=0,
        chassis_serial="None",
        nic_model="pcnet",
        serial_index=1,
        icon_name="pc",
        description="H3C Virtual PC (Comware host)",
    ),
    DeviceModel(
        key="DIY",
        display_name="DIY",
        category="Terminal",
        kind="ipe",
        image_name="diy.vmdk",
        ini_section="MSR36",
        ram_mb=512,
        device_id=0,
        type_code=1100,
        slot_id=0,
        chassis_serial="None",
        nic_model="pcnet",
        serial_index=1,
        icon_name="DIY",
        description="HCL configurable DIY Comware device",
    ),
    DeviceModel(
        key="OpenWrt",
        display_name="OpenWrt",
        category="Terminal",
        kind="linux_ide",
        image_name="openwrt.vdi",
        ini_section="Server2",
        ram_mb=256,
        nic_model="e1000",
        serial_index=0,
        icon_name="router",
        default_ports=4,
        description="OpenWrt 22.03 Linux host/router",
    ),
    DeviceModel(
        key="Mobile",
        display_name="Mobile STA",
        category="WLAN",
        kind="linux_ide",
        image_name="mobile.vmdk",
        ini_section="Phone",
        ram_mb=256,
        nic_model="e1000",
        serial_index=0,
        icon_name="phone",
        default_ports=2,
        description="HCL wireless STA Linux VM",
    ),
    DeviceModel(
        key="Server",
        display_name="Linux Server",
        category="Terminal",
        kind="alpine_virt",
        image_name="server.vmdk",
        ini_section="Server",
        ram_mb=512,
        nic_model="e1000",
        serial_index=0,
        icon_name="server",
        default_ports=4,
        default_login="root / 123456",
        description="Alpine Linux 3.14 x86_64 server",
    ),
    DeviceModel(
        key="Hub",
        display_name="L2 Hub / Switch",
        category="Network",
        kind="hub",
        image_name="",
        ini_section="HUB",
        ram_mb=0,
        nic_model="none",
        serial_index=-1,
        icon_name="HUB",
        default_ports=8,
        description="Built-in lightweight L2 switching hub",
    ),
)

MODEL_MAP: dict[str, DeviceModel] = {m.key.lower(): m for m in DEVICE_MODELS}


def get_model(name: str) -> DeviceModel:
    """Look up a DeviceModel case-insensitively."""
    key = name.strip().lower()
    if key in MODEL_MAP:
        return MODEL_MAP[key]
    aliases = {
        "msr36": "msr36-20",
        "s5800": "s5820v2-54qs-ge",
        "s5820": "s5820v2-54qs-ge",
        "s5820v2": "s5820v2-54qs-ge",
        "server2": "openwrt",
        "vsr88": "vsr-88",
    }
    if key in aliases:
        return MODEL_MAP[aliases[key]]
    raise KeyError(f"Unknown device model: {name}")


def _shorten_if_name(name: str) -> str:
    """Turn e.g. 'GE_0/0' or 'GE1/0/1' or 'ETH 1' cleanly into concise display names."""
    cleaned = name.replace("_", "").replace(" ", "")
    cleaned = re.sub(r"^GigabitEthernet", "GE", cleaned)
    cleaned = re.sub(r"^Ten-GigabitEthernet", "XGE", cleaned)
    cleaned = re.sub(r"^FortyGigE", "FGE", cleaned)
    cleaned = re.sub(r"^M-GigabitEthernet", "M-GE", cleaned)
    return cleaned


def parse_device_info(ini_path: Path) -> tuple[dict[str, int], dict[str, dict[int, InterfaceSpec]]]:
    """Parse HCL deviceInfo.ini into (phy_port_values, sections[sec][ifno])."""
    text = ini_path.read_text(encoding="latin1")
    phy_map: dict[str, int] = {}
    sections: dict[str, dict[int, InterfaceSpec]] = {}
    cur_sec: str | None = None
    cur_if: int | None = None

    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or line.startswith(";"):
            continue
        if line.startswith("[[") and line.endswith("]]"):
            cur_if = int(line[2:-2])
            if cur_sec is not None:
                sections.setdefault(cur_sec, {})
            continue
        if line.startswith("[") and line.endswith("]"):
            cur_sec = line[1:-1].strip()
            cur_if = None
            sections.setdefault(cur_sec, {})
            continue
        if "=" not in line or cur_sec is None:
            continue
        key, val = [part.strip() for part in line.split("=", 1)]
        if cur_sec == "PHY_PORT_VALUE":
            phy_map[key] = int(val)
        elif cur_if is not None:
            phy_val = phy_map[val] if val in phy_map else int(val)
            sections[cur_sec][cur_if] = InterfaceSpec(
                ifno=cur_if,
                name=key,
                short_name=_shorten_if_name(key),
                phy_name=val,
                phy_value=phy_val,
            )

    return phy_map, sections


def _comware_if_names(model: DeviceModel, ifno: int, raw_prefix: str) -> tuple[str, str]:
    """Return (full_name, short_name) matching Comware CLI interface naming."""
    p = raw_prefix.strip().upper().replace("_", "").replace(" ", "")
    if model.key == "MSR36-20":
        msr_map = {
            0: ("GigabitEthernet0/0", "GE0/0"),
            1: ("GigabitEthernet0/1", "GE0/1"),
            2: ("GigabitEthernet0/2", "GE0/2"),
            3: ("Serial1/0", "Ser1/0"),
            4: ("Serial2/0", "Ser2/0"),
            5: ("Serial3/0", "Ser3/0"),
            6: ("Serial4/0", "Ser4/0"),
            7: ("GigabitEthernet5/0", "GE5/0"),
            8: ("GigabitEthernet5/1", "GE5/1"),
            9: ("GigabitEthernet6/0", "GE6/0"),
            10: ("GigabitEthernet6/1", "GE6/1"),
        }
        if ifno in msr_map:
            return msr_map[ifno]
    if model.key in ("VSR-88", "DIY"):
        if "SER" in p:
            return (f"Serial0/0/{ifno}", f"Ser0/0/{ifno}")
        return (f"GigabitEthernet0/0/{ifno}", f"GE0/0/{ifno}")
    if model.key in ("S5820V2-54QS-GE", "S6850"):
        if p.startswith("M-GE") or ifno == 0:
            return ("M-GigabitEthernet0/0/0", "M-GE0/0/0")
        if p == "FGE" or ifno >= 53:
            return (f"FortyGigE1/0/{ifno}", f"FGE1/0/{ifno}")
        if p == "XGE" or 49 <= ifno <= 52:
            return (f"Ten-GigabitEthernet1/0/{ifno}", f"XGE1/0/{ifno}")
        return (f"GigabitEthernet1/0/{ifno}", f"GE1/0/{ifno}")
    if model.key in ("F1060", "F1090"):
        return (f"GigabitEthernet1/0/{ifno}", f"GE1/0/{ifno}")
    if model.key == "PC":
        return (f"GigabitEthernet0/0/{ifno}", f"GE0/0/{ifno}")
    if model.key == "AC":
        if p == "XGE":
            return (f"Ten-GigabitEthernet1/0/{ifno + 1}", f"XGE1/0/{ifno + 1}")
        return (f"GigabitEthernet1/0/{ifno + 1}", f"GE1/0/{ifno + 1}")
    if model.key == "AP":
        if "RADIO" in p:
            return (f"WLAN-Radio1/0/{ifno - 1}", f"Radio1/0/{ifno - 1}")
        return (f"GigabitEthernet1/0/{ifno + 1}", f"GE1/0/{ifno + 1}")
    return (f"{raw_prefix}{ifno}", f"{_shorten_if_name(raw_prefix)}{ifno}")


def get_interfaces_for_model(
    model: DeviceModel,
    sections: dict[str, dict[int, InterfaceSpec]] | None = None,
) -> list[InterfaceSpec]:
    """Return ordered list of interfaces available for a device model."""
    if model.kind == "hub":
        return [
            InterfaceSpec(i, f"Port{i + 1}", f"P{i + 1}", "HUB_PORT", 1)
            for i in range(model.default_ports)
        ]

    if model.kind in ("linux_ide", "alpine_virt"):
        # Linux VMs map eth0, eth1, ... sequentially to QEMU e1000 NICs.
        return [
            InterfaceSpec(i, f"eth{i}", f"eth{i}", "PHY_ETH_GE", 3)
            for i in range(model.default_ports)
        ]

    if sections and model.ini_section in sections and sections[model.ini_section]:
        sec = sections[model.ini_section]
        out: list[InterfaceSpec] = []
        for ifno in sorted(sec):
            raw = sec[ifno]
            full_name, short_name = _comware_if_names(model, ifno, raw.name)
            out.append(
                InterfaceSpec(
                    ifno=raw.ifno,
                    name=full_name,
                    short_name=short_name,
                    phy_name=raw.phy_name,
                    phy_value=raw.phy_value,
                )
            )
        return out

    # Fallback if deviceInfo.ini isn't extracted yet
    return [InterfaceSpec(i, f"GigabitEthernet0/{i}", f"GE0/{i}", "PHY_ETH_GE", 3) for i in range(4)]


def encode_dmi_serial(if_specs: dict[int, InterfaceSpec] | list[InterfaceSpec]) -> str:
    """Encode interface capability vector into VirtualBox/HCL DmiBoardSerial bytes.

    Matches SimwareVM::__getIFInfo: missing indices emit 71 ('G'); values >= 127
    escape as [127, val - 126].
    """
    by_ifno = if_specs if isinstance(if_specs, dict) else {s.ifno: s for s in if_specs}
    if not by_ifno:
        return ""
    max_if = max(by_ifno)
    out: list[int] = []
    for idx in range(max_if + 1):
        spec = by_ifno.get(idx)
        if spec is None:
            out.append(71)
        elif spec.phy_value >= 127:
            out.extend([127, spec.phy_value - 126])
        else:
            out.append(spec.phy_value)
    return bytes(out).decode("latin1")
