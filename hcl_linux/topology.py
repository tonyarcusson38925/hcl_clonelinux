"""Topology project schema (.hcl.json), port allocation, and interface helpers."""

from dataclasses import asdict, dataclass, field
import json
from pathlib import Path
from typing import Any

from hcl_linux.config import AssetPaths, DEFAULT_CONSOLE_PORT_BASE, DEFAULT_UDP_PORT_BASE
from hcl_linux.models import (
    DeviceModel,
    InterfaceSpec,
    get_interfaces_for_model,
    get_model,
    parse_device_info,
)


@dataclass
class NodeSpec:
    """Single node definition persisted inside a topology file."""

    name: str
    model: str
    node_id: int
    x: float = 120.0
    y: float = 120.0
    ram_mb: int | None = None
    console_port: int = 0
    ifmap_port: int = 0
    ifmap_ctl_port: int = 0


@dataclass
class LinkSpec:
    """Point-to-point cable between two node interfaces."""

    id: str
    a_node: str
    a_ifno: int
    b_node: str
    b_ifno: int
    up: bool = True


@dataclass
class Topology:
    """Serializable HCL topology project."""

    name: str
    version: int = 1
    nodes: list[NodeSpec] = field(default_factory=list)
    links: list[LinkSpec] = field(default_factory=list)
    captures: list[dict[str, Any]] = field(default_factory=list)

    def get_node(self, name: str) -> NodeSpec:
        """Return NodeSpec by hostname or raise KeyError."""
        for node in self.nodes:
            if node.name == name:
                return node
        raise KeyError(f"Node not found: {name}")

    def has_node(self, name: str) -> bool:
        """Return True if node exists in topology."""
        return any(n.name == name for n in self.nodes)

    def next_node_id(self) -> int:
        """Allocate smallest free node_id in [1..254]."""
        used = {n.node_id for n in self.nodes}
        for candidate in range(1, 255):
            if candidate not in used:
                return candidate
        raise RuntimeError("Maximum node ID limit (254) reached")

    def allocate_node_ports(self, node_id: int) -> tuple[int, int, int]:
        """Deterministically derive (console_port, ifmap_vm_port, ifmap_ctl_port) avoiding collisions."""
        used_ports = {
            p
            for n in self.nodes
            for p in (n.console_port, n.ifmap_port, n.ifmap_ctl_port)
            if p > 0
        }
        con = DEFAULT_CONSOLE_PORT_BASE + node_id
        while con in used_ports:
            con += 1
        vm_ifmap = DEFAULT_UDP_PORT_BASE + node_id * 100
        ctl_ifmap = vm_ifmap + 1
        while vm_ifmap in used_ports or ctl_ifmap in used_ports:
            vm_ifmap += 2
            ctl_ifmap = vm_ifmap + 1
        return con, vm_ifmap, ctl_ifmap

    def add_node(self, model_name: str, name: str | None = None, x: float = 160.0, y: float = 160.0, ram_mb: int | None = None) -> NodeSpec:
        """Create and register a new node with unique name, node_id, and ports."""
        model = get_model(model_name)
        if not name:
            prefix = _default_prefix(model)
            idx = 1
            while self.has_node(f"{prefix}{idx}"):
                idx += 1
            name = f"{prefix}{idx}"
        elif self.has_node(name):
            raise ValueError(f"Duplicate node name: {name}")

        nid = self.next_node_id()
        con, vm_p, ctl_p = self.allocate_node_ports(nid)
        spec = NodeSpec(
            name=name,
            model=model.key,
            node_id=nid,
            x=float(x),
            y=float(y),
            ram_mb=ram_mb,
            console_port=con,
            ifmap_port=vm_p,
            ifmap_ctl_port=ctl_p,
        )
        self.nodes.append(spec)
        return spec

    def remove_node(self, name: str) -> list[LinkSpec]:
        """Remove a node and any attached links, returning removed links."""
        if not self.has_node(name):
            raise KeyError(f"Node not found: {name}")
        removed = [lk for lk in self.links if lk.a_node == name or lk.b_node == name]
        self.links = [lk for lk in self.links if lk.a_node != name and lk.b_node != name]
        self.nodes = [n for n in self.nodes if n.name != name]
        return removed

    def connected_ifnos(self, node_name: str) -> list[int]:
        """Return sorted list of unique ifnos connected to `node_name`."""
        ports: set[int] = set()
        for lk in self.links:
            if lk.a_node == node_name:
                ports.add(lk.a_ifno)
            if lk.b_node == node_name:
                ports.add(lk.b_ifno)
        return sorted(ports)

    def is_port_busy(self, node_name: str, ifno: int) -> bool:
        """Return True if `(node_name, ifno)` is already cabled."""
        return any(
            (lk.a_node == node_name and lk.a_ifno == ifno)
            or (lk.b_node == node_name and lk.b_ifno == ifno)
            for lk in self.links
        )

    def add_link(self, a_node: str, a_ifno: int, b_node: str, b_ifno: int) -> LinkSpec:
        """Add a point-to-point link validating node existence and port availability."""
        if a_node == b_node and a_ifno == b_ifno:
            raise ValueError("Cannot connect an interface to itself")
        self.get_node(a_node)
        self.get_node(b_node)
        if self.is_port_busy(a_node, a_ifno):
            raise ValueError(f"Interface busy: {a_node}#{a_ifno}")
        if self.is_port_busy(b_node, b_ifno):
            raise ValueError(f"Interface busy: {b_node}#{b_ifno}")
        idx = 1
        used_ids = {lk.id for lk in self.links}
        while f"L{idx}" in used_ids:
            idx += 1
        link = LinkSpec(
            id=f"L{idx}",
            a_node=a_node,
            a_ifno=int(a_ifno),
            b_node=b_node,
            b_ifno=int(b_ifno),
            up=True,
        )
        self.links.append(link)
        return link

    def remove_link(self, link_id: str) -> LinkSpec:
        """Remove a link by ID."""
        for idx, lk in enumerate(self.links):
            if lk.id == link_id:
                return self.links.pop(idx)
        raise KeyError(f"Link not found: {link_id}")

    def to_dict(self) -> dict[str, Any]:
        """Serialize topology into JSON-compatible dictionary."""
        return {
            "name": self.name,
            "version": self.version,
            "nodes": [asdict(n) for n in self.nodes],
            "links": [asdict(lk) for lk in self.links],
            "captures": list(self.captures),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Topology":
        """Deserialize topology from JSON dictionary."""
        return cls(
            name=str(data.get("name", "lab")),
            version=int(data.get("version", 1)),
            nodes=[NodeSpec(**item) for item in data.get("nodes", [])],
            links=[LinkSpec(**item) for item in data.get("links", [])],
            captures=list(data.get("captures", [])),
        )

    def save(self, path: Path) -> None:
        """Persist topology JSON to disk."""
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(self.to_dict(), indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    @classmethod
    def load(cls, path: Path) -> "Topology":
        """Load topology JSON from disk."""
        return cls.from_dict(json.loads(path.read_text(encoding="utf-8")))


def _default_prefix(model: DeviceModel) -> str:
    return {
        "Router": "R",
        "Switch": "SW",
        "Firewall": "FW",
        "WLAN": "AC" if model.key == "AC" else ("AP" if model.key == "AP" else "STA"),
        "Terminal": model.key,
        "Network": "Hub",
    }.get(model.category, "N")


class InterfaceResolver:
    """Lookup helper mapping model interface names/aliases <-> numeric IFNO."""

    def __init__(self, paths: AssetPaths) -> None:
        if paths.device_info_ini.exists():
            _, self.sections = parse_device_info(paths.device_info_ini)
        else:
            self.sections = {}

    def list_interfaces(self, model_name: str) -> list[InterfaceSpec]:
        """Return ordered interface list for a model."""
        return get_interfaces_for_model(get_model(model_name), self.sections)

    def resolve_ifno(self, model_name: str, token: str | int) -> InterfaceSpec:
        """Resolve an integer IFNO or name like 'GE0/0', 'GigabitEthernet0/0', 'eth0', 'P1'."""
        specs = self.list_interfaces(model_name)
        if isinstance(token, int) or (isinstance(token, str) and token.isdigit()):
            target = int(token)
            for sp in specs:
                if sp.ifno == target:
                    return sp
            raise KeyError(f"Interface IFNO {target} not valid for {model_name}")

        norm = _norm_if(str(token))
        for sp in specs:
            if norm in (_norm_if(sp.name), _norm_if(sp.short_name)):
                return sp
        raise KeyError(f"Interface '{token}' not found on {model_name}")


def _norm_if(s: str) -> str:
    s = s.strip().lower().replace("_", "").replace(" ", "")
    s = (
        s.replace("m-gigabitethernet", "m-ge")
        .replace("ten-gigabitethernet", "xge")
        .replace("gigabitethernet", "ge")
        .replace("fortygige", "fge")
        .replace("serial", "ser")
        .replace("port", "p")
    )
    return s
