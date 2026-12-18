<div align="center">

# HCL Linux (`hcl-linux`)

**Native Linux Compatibility Runner & GTK4 Visual Workbench for HCL (Comware V7)**

[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Python](https://img.shields.io/badge/Python-3.10%2B-3776ab.svg)](pyproject.toml)
[![UI](https://img.shields.io/badge/GUI-GTK4%20%2B%20VTE%203.91-4a86cf.svg)](#)
[![Virtualization](https://img.shields.io/badge/Runtime-QEMU%2FKVM%20(x86__64)-orange.svg)](#)

[简体中文](#简体中文) · [English](#english)

</div>

---

## 简体中文

### 项目简介

**HCL Linux** 是一个面向 Linux 桌面环境的第三方、非官方 HCL（v5.10.4）原生兼容运行器与 GTK4 可视化仿真工作台。它通过 **QEMU/KVM (`qemu-system-x86_64`)** 直接加载从本地 `HCL_v5.10.4-Setup.zip` 提取的磁盘镜像与 Comware `simware.ipe` 内核/initrd，实现多设备组网、独立控制台交互与数据包抓包。

> [!IMPORTANT]
> **仓库范围与免责声明**
> - 本仓库**仅包含**应用源码、自动化测试与打包安装脚本，**不包含也不分发**任何 HCL 安装包、提取的磁盘镜像、内核、图标、默认设备配置或打包产物（均已在 `.gitignore` 中排除）。
> - 请通过合法渠道获取 HCL v5.10.4 并遵守其软件许可协议；**H3C / HCL / Comware** 商标归新华三技术有限公司所有，本项目为独立开源兼容工具，**非**新华三官方发布软件。

### 核心特性

- **原生 QEMU/KVM Comware V7 引擎**：自动解析 `simware.ipe` 提取内核与根文件系统，按机型注入精确 SMBIOS/DMI 序列号、串口映射与网卡参数，**无需 VirtualBox**。
- **用户态高速交换与抓包**：内置 `SwitchFabric` UDP 交换矩阵与 `IFMAP` 链路状态服务，支持链路状态感知、帧长自动填充与标准 `.pcap` 实时抓包。
- **GTK4 + VTE 3.91 图形工作台**：支持 **简体中文 / English** 实时切换、画布拖拽连线、节点启停与状态展示、嵌入式 VTE 终端标签页，以及桌面图标安装（`./hcl install-desktop`）。
- **完备 CLI 与便捷脚本**：提供实验室启停守护进程、拓扑管理、交互式串口连接及本地安装/打包脚本（`install.sh` / `uninstall.sh` / `scripts/package.py`）。

### 支持设备列表

| 类别 | 型号 | 镜像 / 内核类型 | 说明 |
| :--- | :--- | :--- | :--- |
| 路由器 | `MSR36-20`、`VSR-88` | Comware V7 (`ipe`) | 支持多口路由与完整 Comware CLI |
| 交换机与集线器 | `S5820V2-54QS-GE`、`S6850`、`Hub` | Comware V7 (`ipe`) / 原生桥接 | 支持二/三层交换与原生 Hub 泛洪 |
| 防火墙 | `F1060`、`F1090` | Comware V7 (`ipe`) | 默认凭据 `admin` / `admin` |
| 无线 WLAN | `AC` (`WX5540H`)、`AP` (`WA6320`)、`Mobile` | Comware V7 (`ipe`) / Linux | 支持无线控制器与 AP 组网 |
| 终端与主机 | `PC`、`DIY`、`OpenWrt`、`Server` | Alpine Linux (`root` / `123456`) / Linux | 虚拟主机与通用网络测试节点 |

### 运行环境要求（Fedora / Linux）

- `qemu-system-x86_64`、`qemu-img`（建议开启 `/dev/kvm` 硬件加速）
- `7z`（`p7zip` / `7zip`）
- Python `3.10+` 与 PyGObject（`Gtk 4.0`、`Rsvg 2.0`、`Vte 3.91`）

### 快速开始

1. **获取仓库并放入本地安装包**（切勿提交或二次分发 `HCL_v5.10.4-Setup.zip`）：
   ```bash
   git clone https://github.com/tonyarcusson38925/hcl_clonelinux.git
   cd hcl_clonelinux
   # 将本地合法获取的 HCL_v5.10.4-Setup.zip 放到仓库根目录
   ```
2. **初始化运行资产**（自动生成本地 `assets/images/*.qcow2`、`assets/kernels/`、`assets/icons/`、`assets/devicecfgs/` 与 `assets/meta/deviceInfo.ini`）：
   ```bash
   ./hcl init-assets
   ```
3. **启动图形工作台或安装桌面入口**：
   ```bash
   ./hcl gui
   ./hcl lang zh
   ./hcl install-desktop
   ```
4. **命令行方式运行实验**：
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
   ./hcl console lab.hcl.json R1      # 按 Ctrl+] 断开连接
   ./hcl down lab.hcl.json
   ```

### 项目结构与打包

```text
hcl_linux/       核心包（QEMU 运行器、IPE 提取、网络矩阵、CLI 与 GTK4 GUI）
tests/           单元测试、GTK4 离屏 GUI 测试与 QEMU/KVM 集成测试
scripts/         便携打包脚本（package.py）
install.sh       用户级安装脚本（支持 --check / --in-place）
uninstall.sh     用户级卸载脚本
hcl              命令行与图形界面启动入口
LICENSE          MIT 开源协议
assets/          本地提取的镜像/内核/图标（被 .gitignore 忽略）
projects/        本地实验工程目录（被 .gitignore 忽略）
dist/            本地打包输出目录（被 .gitignore 忽略）
```

如需构建本地仅代码包（`--lite`）或个人离线备份包：
```bash
python3 scripts/package.py --lite    # 仅打包源码（用于公开分发）
python3 scripts/package.py           # 包含本地提取镜像的离线归档（仅限个人本地备份）
```

### 测试

```bash
# 运行核心单元与 GUI 测试
python3 -m unittest tests.test_core tests.test_gui -v

# 运行包含真实 QEMU/KVM 联调在内的完整测试套件
python3 -m unittest discover -s tests -v
```

### 开源协议

本项目源代码采用 [MIT License](LICENSE) 开源；用户本地提取的第三方磁盘镜像与内核仍受其原版权方许可协议约束。

---

## English

### Overview

**HCL Linux** is an unofficial, open-source Linux compatibility runner and GTK4 visual workbench for **HCL v5.10.4** powered by **QEMU/KVM (`qemu-system-x86_64`)**. It extracts disk images, Comware `simware.ipe` kernels/initrds, interface definitions, and UI icons directly from your local `HCL_v5.10.4-Setup.zip`.

> [!IMPORTANT]
> **Repository Scope & Disclaimer**
> - This repository contains **only** the open-source application code, tests, and installation/packaging scripts. It intentionally does **not** contain or redistribute the HCL installer, extracted disk images, kernels, icons, device configurations, saved labs, packet captures, or packaged releases — all of which are excluded by `.gitignore`.
> - Obtain HCL v5.10.4 through legitimate channels and comply with its license terms. **H3C**, **HCL**, and **Comware** belong to New H3C Technologies Co., Ltd.; this project is an independent interoperability tool and is **not** an official H3C release.

### Key Features

- **Native QEMU/KVM Comware Runtime**: Unpacks `simware.ipe` kernels/initrds locally and launches VMs with accurate SMBIOS/DMI serials, NIC models, and serial port layouts — **no VirtualBox required**.
- **Userspace Fabric & PCAP Capture**: Includes `SwitchFabric`, `IFMAP` link-state signaling, runt-frame padding for Comware `pcnet32`, and live `.pcap` capture.
- **GTK4 + VTE 3.91 Visual Workbench**: Bilingual **English / 简体中文** UI, interactive topology canvas, wiring, per-node lifecycle controls, embedded VTE console tabs, and desktop integration (`./hcl install-desktop`).
- **Full CLI & Portable Tooling**: Background lab daemon, serial console attachment, plus `install.sh`, `uninstall.sh`, and `scripts/package.py`.

### Supported Models

| Category | Models | Backend | Notes |
| :--- | :--- | :--- | :--- |
| Routers | `MSR36-20`, `VSR-88` | Comware V7 (`ipe`) | Full Comware routing CLI |
| Switches | `S5820V2-54QS-GE`, `S6850`, `Hub` | Comware V7 (`ipe`) / Native | L2/L3 switching & native repeater hub |
| Firewalls | `F1060`, `F1090` | Comware V7 (`ipe`) | Default login `admin` / `admin` |
| WLAN | `AC` (`WX5540H`), `AP` (`WA6320`), `Mobile` | Comware V7 (`ipe`) / Linux | Controller & AP topologies |
| Terminals / Hosts | `PC`, `DIY`, `OpenWrt`, `Server` | Alpine Linux (`root`/`123456`) / Linux | Virtual host & endpoint nodes |

### Requirements (Fedora / Linux)

- `qemu-system-x86_64`, `qemu-img` (with KVM `/dev/kvm`)
- `7z` (`p7zip` / `7zip`)
- Python `3.10+` with PyGObject (`Gtk 4.0`, `Rsvg 2.0`, `Vte 3.91`)

### Quick Start

1. **Clone the repository and place your locally obtained `HCL_v5.10.4-Setup.zip`** in the repository root (do not commit or redistribute it):
   ```bash
   git clone https://github.com/tonyarcusson38925/hcl_clonelinux.git
   cd hcl_clonelinux
   ```
2. **Initialize local assets** (`assets/images/*.qcow2`, `assets/kernels/`, `assets/icons/`, `assets/devicecfgs/`, `assets/meta/deviceInfo.ini`):
   ```bash
   ./hcl init-assets
   ```
3. **Launch the GTK4 workbench** (or install desktop shortcuts into `~/.local/share`):
   ```bash
   ./hcl gui
   ./hcl lang en
   ./hcl install-desktop
   ```
4. **Or manage labs from the CLI**:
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

### Project Layout & Packaging

```text
hcl_linux/       Application runtime, QEMU orchestrator, network fabric, CLI, and GTK4 GUI
tests/           Unit, headless GTK4 GUI, and live QEMU integration tests
scripts/         Portable release packager (package.py)
install.sh       User-local installer (--check / --in-place / --prefix)
uninstall.sh     User-local uninstaller
hcl              CLI / GUI launcher
LICENSE          MIT License
assets/          Local extracted images, kernels, and icons (gitignored)
projects/        Local lab workspaces and runtime state (gitignored)
dist/            Local packaged archives (gitignored)
```

Build a code-only (`--lite`) archive for distribution, or a full self-contained archive strictly for personal offline backup:
```bash
python3 scripts/package.py --lite
python3 scripts/package.py
```

### Tests

```bash
# Run core unit & GUI tests
python3 -m unittest tests.test_core tests.test_gui -v

# Run full suite including live QEMU/KVM integration tests
python3 -m unittest discover -s tests -v
```

### License

All source code in this repository is licensed under the [MIT License](LICENSE). Third-party disk images, kernels, and binaries extracted locally by the user remain subject to their respective owners' licenses.
