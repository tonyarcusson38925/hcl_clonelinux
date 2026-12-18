# HCL Linux (`hcl-linux`)

Unofficial native Linux compatibility runner and GTK4 visual workbench for **HCL v5.10.4** using QEMU/KVM, extracting disk images, Comware `simware.ipe` kernels/initrds, interface definitions, and UI icons directly from your local `HCL_v5.10.4-Setup.zip`.

## Repository Scope & Disclaimer

This repository contains **only** the open-source application source code, tests, and packaging scripts. It intentionally does **not** contain or redistribute the HCL installer, extracted disk images, kernels, icons, device configurations, saved labs, packet captures, or packaged releases. Those files are local-only or third-party content excluded by `.gitignore`.

Obtain HCL v5.10.4 through legitimate channels and comply with its license terms. H3C and HCL are trademarks of New H3C Technologies Co., Ltd.; this project is an independent, unofficial interoperability tool and is **not** affiliated with, endorsed by, or an official H3C release.

## Requirements (Fedora / Linux)
- `qemu-system-x86_64`, `qemu-img` (with KVM `/dev/kvm`)
- `7z` (`p7zip` / `7zip`)
- Python 3.10+ with PyGObject (`Gtk 4.0`, `Rsvg 2.0`, `Vte 3.91`)

## Quick Start

1. **Clone the repository and supply the HCL installer**. Place your locally obtained `HCL_v5.10.4-Setup.zip` in the repository root. Do not commit or redistribute this file.
   ```bash
   git clone https://github.com/tonyarcusson38925/hcl_clonelinux.git
   cd hcl_clonelinux
   ```

2. **Initialize assets** (creates `assets/images/*.qcow2`, `assets/kernels/`, `assets/icons/`, `assets/devicecfgs/`, and `assets/meta/deviceInfo.ini`):
   ```bash
   ./hcl init-assets
   ```

3. **Launch the visual GTK4 workbench** (supports live **简体中文 / English** switching in the header bar or `--lang zh|en`; optional `./hcl install-desktop` installs app launcher + icons into `~/.local/share`):
   ```bash
   ./hcl gui
   ./hcl lang zh
   ./hcl install-desktop
   ```

4. **Or manage labs entirely from the CLI**:
   ```bash
   ./hcl models
   ./hcl init lab.hcl.json --name mylab
   ./hcl add-node lab.hcl.json MSR36-20 --name R1
   ./hcl add-node lab.hcl.json S6850 --name SW1
   ./hcl add-node lab.hcl.json MSR36-20 --name R2
   ./hcl add-link lab.hcl.json R1:GE0/0 SW1:GE1/0/1
   ./hcl add-link lab.hcl.json SW1:GE1/0/2 R2:GE0/0
   ./hcl up -d lab.hcl.json
   ./hcl status lab.hcl.json
   ./hcl capture start lab.hcl.json R1:GE0/0 --out r1_ge0.pcap
   ./hcl console lab.hcl.json R1      # Ctrl+] to detach
   ./hcl down lab.hcl.json
   ```

## Project Layout

```text
hcl_linux/       Application, GUI, topology, VM runtime, and network fabric
tests/           Unit, GUI, and live QEMU integration tests
scripts/         Portable release packaging
assets/          Local generated/third-party assets (not tracked)
projects/        Local labs and runtime state (not tracked)
dist/            Local packaged releases (not tracked)
hcl              Command-line launcher
install.sh       User-local installer
uninstall.sh     User-local uninstaller
```

## Tests

Run the core test suite after initializing assets:

```bash
python3 -m unittest tests.test_core -v
```

Run all tests, including the GTK4 and live QEMU/KVM integration tests, on a workstation with the required graphical and virtualization dependencies:

```bash
python3 -m unittest discover -s tests -v
```

## Supported Models
- **Routers**: `MSR36-20`, `VSR-88`
- **Switches**: `S5820V2-54QS-GE`, `S6850`, `Hub` (built-in L2 learning switch/hub)
- **Firewalls**: `F1060` (`admin`/`admin`), `F1090`
- **WLAN**: `AC` (`WX5540H`), `AP` (`WA6320`), `Mobile`
- **Terminals / Hosts**: `PC`, `DIY`, `OpenWrt`, `Server` (`Alpine Linux`, `root`/`123456`)

## Packaging & Portable Installation

Build a self-contained portable `.tar.zst` archive (with all extracted disk images, kernels, configs, and UI/desktop icons):
```bash
python3 scripts/package.py
```
Outputs `dist/hcl-linux-<version>-linux-x86_64.tar.zst` and `.sha256` (pass `--lite` for a code-only bundle).

Install from an extracted bundle on any Linux workstation:
```bash
tar --zstd -xf hcl-linux-0.1.0-linux-x86_64.tar.zst
cd hcl-linux-0.1.0-linux-x86_64
./install.sh          # Installs into ~/.local/share/hcl-linux, ~/.local/bin/hcl, and GNOME desktop
```

> Note: Public GitHub releases only distribute source code (`--lite`); full `.tar.zst` bundles containing local extracted images are strictly for your own personal/offline backup and must not be redistributed.

## License

Source code in this repository is licensed under the [MIT License](LICENSE). Third-party disk images, kernels, and binaries extracted locally by the user remain subject to their respective owners' licenses.
