"""Workspace paths and global constants for HCL Linux."""

from dataclasses import dataclass
import os
from pathlib import Path


DEFAULT_WORKSPACE = Path(__file__).resolve().parent.parent
SETUP_ZIP_NAME = "HCL_v5.10.4-Setup.zip"
SETUP_EXE_NAME = "HCL_v5.10.4-Setup.exe"

# Port allocation defaults (loopback only)
DEFAULT_CONSOLE_PORT_BASE = 21000
DEFAULT_UDP_PORT_BASE = 22000


@dataclass(frozen=True)
class AssetPaths:
    """Resolved filesystem paths for extracted HCL assets and runtime state."""

    workspace: Path
    setup_zip: Path
    assets_dir: Path
    images_dir: Path
    kernels_dir: Path
    configs_dir: Path
    icons_dir: Path
    meta_dir: Path
    projects_dir: Path

    @classmethod
    def from_workspace(cls, workspace: Path | None = None) -> "AssetPaths":
        """Build standard workspace asset paths."""
        env_ws = os.environ.get("HCL_WORKSPACE", "").strip()
        ws = (workspace or (Path(env_ws) if env_ws else DEFAULT_WORKSPACE)).expanduser().resolve()
        assets = ws / "assets"
        if ws.exists() and not os.access(ws, os.W_OK):
            state_home = Path(os.environ.get("XDG_STATE_HOME", "").strip() or (Path.home() / ".local" / "state"))
            projects_dir = state_home / "hcl-linux" / "projects"
        else:
            projects_dir = ws / "projects"
        return cls(
            workspace=ws,
            setup_zip=ws / SETUP_ZIP_NAME,
            assets_dir=assets,
            images_dir=assets / "images",
            kernels_dir=assets / "kernels",
            configs_dir=assets / "devicecfgs",
            icons_dir=assets / "icons",
            meta_dir=assets / "meta",
            projects_dir=projects_dir,
        )

    @property
    def device_info_ini(self) -> Path:
        """Path to extracted HCL deviceInfo.ini."""
        return self.meta_dir / "deviceInfo.ini"

    @property
    def manifest_json(self) -> Path:
        """Path to asset extraction marker manifest."""
        return self.meta_dir / "manifest.json"
