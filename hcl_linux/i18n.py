"""Bilingual (Simplified Chinese / English) localization and preference storage."""

import json
import os
from pathlib import Path
from typing import Any

from hcl_linux.config import AssetPaths


SUPPORTED_LANGS: tuple[str, ...] = ("zh", "en")
LANG_DISPLAY_NAMES: dict[str, str] = {
    "zh": "简体中文",
    "en": "English",
}


def normalize_lang(raw: str | None) -> str | None:
    """Normalize locale/language token to 'zh' or 'en', or None if unrecognized."""
    if not raw:
        return None
    val = raw.strip().lower().replace("-", "_")
    if val.startswith("zh") or val in {"cn", "chinese", "简体中文", "中文"}:
        return "zh"
    if val.startswith("en") or val in {"english"}:
        return "en"
    return None


def _prefs_path(paths: AssetPaths, write: bool = False) -> Path:
    local_pf = paths.meta_dir / "prefs.json"
    if not write:
        if local_pf.exists():
            return local_pf
        cfg_home = Path(os.environ.get("XDG_CONFIG_HOME", "").strip() or (Path.home() / ".config"))
        return cfg_home / "hcl-linux" / "prefs.json"
    probe = paths.meta_dir if paths.meta_dir.exists() else paths.workspace
    if probe.exists() and not os.access(probe, os.W_OK):
        cfg_home = Path(os.environ.get("XDG_CONFIG_HOME", "").strip() or (Path.home() / ".config"))
        return cfg_home / "hcl-linux" / "prefs.json"
    return local_pf


def load_lang_preference(paths: AssetPaths | None = None, cli_lang: str | None = None) -> str:
    """Resolve UI/CLI language priority: CLI flag -> HCL_LANG env -> prefs.json -> system locale -> 'en'."""
    for candidate in (cli_lang, os.environ.get("HCL_LANG")):
        norm = normalize_lang(candidate)
        if norm is not None:
            return norm

    if paths is not None:
        pf = _prefs_path(paths)
        if pf.exists():
            try:
                data = json.loads(pf.read_text(encoding="utf-8"))
                norm = normalize_lang(data.get("lang"))
                if norm is not None:
                    return norm
            except Exception:
                pass

    for env_key in ("LC_ALL", "LC_MESSAGES", "LANG"):
        norm = normalize_lang(os.environ.get(env_key))
        if norm is not None:
            return norm

    return "en"


def save_lang_preference(paths: AssetPaths, lang: str) -> str:
    """Persist selected language ('zh' or 'en') into writable workspace/user prefs.json."""
    norm = normalize_lang(lang) or "en"
    pf = _prefs_path(paths, write=True)
    pf.parent.mkdir(parents=True, exist_ok=True)
    existing: dict[str, Any] = {}
    if pf.exists():
        try:
            existing = json.loads(pf.read_text(encoding="utf-8"))
        except Exception:
            existing = {}
    existing["lang"] = norm
    pf.write_text(json.dumps(existing, indent=2, ensure_ascii=False), encoding="utf-8")
    return norm


TRANSLATIONS: dict[str, dict[str, str]] = {
    "en": {
        "app.title": "HCL Linux (H3C Cloud Lab)",
        "app.title.untitled": "HCL Linux (untitled)",
        "app.title.file": "HCL Linux - {name} ({file})",
        "hdr.new": "New",
        "hdr.open": "Open",
        "hdr.save": "Save",
        "hdr.save_as": "Save As",
        "hdr.start_all": "Start All",
        "hdr.stop_all": "Stop All",
        "hdr.lang_tip": "Switch interface language (简体中文 / English)",
        "tb.select": "Select / Move",
        "tb.link": "Connect Link",
        "tb.zoom_out": "Zoom -",
        "tb.zoom_reset": "100%",
        "tb.zoom_in": "Zoom +",
        "hint.ready": "Ready",
        "hint.link_mode": "Link mode: click source node, pick port, click target node (Esc to cancel)",
        "hint.link_source": "Link source: {node}:{port} -> click destination node",
        "hint.linked": "Linked {id}: {a_node}:{a_port} <-> {b_node}:{b_port}",
        "dock.events": "Events & Captures",
        "cap.none": "Active captures: none",
        "cap.active": "Active captures: {desc}",
        "cap.pkt_item": "{node}#{ifno} ({packets} pkts -> {file})",
        "con.connecting": "{node}: connecting...",
        "con.connected": "{node}: connected (127.0.0.1:{port})",
        "con.enter": "Enter",
        "con.ctrl_c": "Ctrl+C",
        "con.ctrl_z": "Ctrl+Z",
        "con.pop_out": "Pop Out",
        "port.busy": "In use",
        "port.busy_short": "{short} (busy)",
        "port.tip": "{name} — {state}",
        "port.avail": "Available",
        "menu.open_tab": "Open Console Tab",
        "menu.open_ext": "Open External Terminal",
        "menu.start_node": "Start Node",
        "menu.stop_node": "Stop Node",
        "menu.restart_node": "Restart Node",
        "menu.start_cap": "Start Capture ({lbl})",
        "menu.stop_cap": "Stop Capture ({lbl})",
        "menu.wipe_disks": "Wipe Disks (Reset)",
        "menu.delete_node": "Delete Node",
        "menu.cap_end": "Capture {lbl}",
        "menu.stop_cap_end": "Stop Capture {lbl}",
        "menu.delete_link": "Delete Link ({id})",
        "canvas.cap_tag": "{label} [CAP]",
        "palette.virtual_l2": "Virtual L2",
        "cat.Router": "Router",
        "cat.Switch": "Switch",
        "cat.Firewall": "Firewall",
        "cat.WLAN": "WLAN",
        "cat.Terminal": "Terminal",
        "cat.Network": "Network",
        "desc.MSR36-20": "H3C MSR36-20 Comware V7 router",
        "desc.VSR-88": "H3C VSR-88 high-end Comware V7 router",
        "desc.S5820V2-54QS-GE": "H3C S5820V2-54QS-GE L2/L3 switch",
        "desc.S6850": "H3C S6850 data center switch (MPU mode)",
        "desc.F1060": "H3C SecPath F1060 firewall",
        "desc.F1090": "H3C SecPath F1090 firewall",
        "desc.AC": "H3C WX5540H wireless controller (MPU mode)",
        "desc.AP": "H3C WA6320 Fit AP",
        "desc.PC": "H3C Virtual PC (Comware host)",
        "desc.DIY": "HCL configurable DIY Comware device",
        "desc.OpenWrt": "OpenWrt 22.03 Linux host/router",
        "desc.Mobile": "HCL wireless STA Linux VM",
        "desc.Server": "Alpine Linux 3.14 x86_64 server",
        "desc.Hub": "Built-in lightweight L2 switching hub",
        "log.init": "HCL Linux initialized. Drag devices onto canvas or double-click palette items.",
        "log.added": "Added {name} ({model})",
        "log.link_err": "Link error: {err}",
        "log.cap_write": "Packet capture writing to {path}",
        "log.deleted_node": "Deleted node {name}",
        "log.error": "ERROR: {err}",
        "log.launched_term": "Launched {term} for {node}",
        "log.no_term": "No external terminal emulator found; use built-in Console tab or run: hcl console '{file}' {node}",
        "log.loaded": "Loaded topology: {path}",
        "log.new_topo": "Created new blank topology.",
        "log.saved": "Saved {path}",
        "log.saved_as": "Saved as {path}",
        "cli.col.model": "Model",
        "cli.col.category": "Category",
        "cli.col.kind": "Kind",
        "cli.col.ram": "RAM",
        "cli.col.ports": "Ports",
        "cli.col.notes": "Notes",
        "cli.login": "Login: {cred}",
        "cli.lang_current": "Current language: {code} ({name})",
        "cli.lang_saved": "Default language set to: {code} ({name})",
        "cli.desktop_installed": "Installed desktop entry: {path}",
        "cli.desktop_icons": "Installed {count} hicolor icon(s) ({sample}).",
        "cli.desktop_removed": "Removed {count} desktop integration file(s).",
    },
    "zh": {
        "app.title": "HCL Linux (H3C 云计算实验室)",
        "app.title.untitled": "HCL Linux (未命名拓扑)",
        "app.title.file": "HCL Linux - {name} ({file})",
        "hdr.new": "新建",
        "hdr.open": "打开",
        "hdr.save": "保存",
        "hdr.save_as": "另存为",
        "hdr.start_all": "全部启动",
        "hdr.stop_all": "全部停止",
        "hdr.lang_tip": "切换界面语言 (简体中文 / English)",
        "tb.select": "选择 / 移动",
        "tb.link": "连接链路",
        "tb.zoom_out": "缩小",
        "tb.zoom_reset": "100%",
        "tb.zoom_in": "放大",
        "hint.ready": "就绪",
        "hint.link_mode": "连线模式：点击源设备选择接口，再点击目标设备（按 Esc 取消）",
        "hint.link_source": "已选源端：{node}:{port} -> 请点击目标设备选择对端接口",
        "hint.linked": "已连接 {id}：{a_node}:{a_port} <-> {b_node}:{b_port}",
        "dock.events": "事件与抓包",
        "cap.none": "当前抓包：无",
        "cap.active": "当前抓包：{desc}",
        "cap.pkt_item": "{node}#{ifno} ({packets} 包 -> {file})",
        "con.connecting": "{node}：正在连接串口...",
        "con.connected": "{node}：已连接 (127.0.0.1:{port})",
        "con.enter": "回车",
        "con.ctrl_c": "Ctrl+C",
        "con.ctrl_z": "Ctrl+Z",
        "con.pop_out": "独立终端",
        "port.busy": "已占用",
        "port.busy_short": "{short} (占用)",
        "port.tip": "{name} — {state}",
        "port.avail": "可用",
        "menu.open_tab": "打开串口终端标签",
        "menu.open_ext": "在外部终端窗口打开",
        "menu.start_node": "启动设备",
        "menu.stop_node": "停止设备",
        "menu.restart_node": "重启设备",
        "menu.start_cap": "开始抓包 ({lbl})",
        "menu.stop_cap": "停止抓包 ({lbl})",
        "menu.wipe_disks": "重置磁盘（恢复初始）",
        "menu.delete_node": "删除设备",
        "menu.cap_end": "抓包 {lbl}",
        "menu.stop_cap_end": "停止抓包 {lbl}",
        "menu.delete_link": "断开链路 ({id})",
        "canvas.cap_tag": "{label} [抓包]",
        "palette.virtual_l2": "虚拟二层",
        "cat.Router": "路由器",
        "cat.Switch": "交换机",
        "cat.Firewall": "防火墙",
        "cat.WLAN": "无线设备",
        "cat.Terminal": "终端主机",
        "cat.Network": "网络设备",
        "desc.MSR36-20": "H3C MSR36-20 Comware V7 路由器",
        "desc.VSR-88": "H3C VSR-88 高端 Comware V7 路由器",
        "desc.S5820V2-54QS-GE": "H3C S5820V2-54QS-GE 二/三层交换机",
        "desc.S6850": "H3C S6850 数据中心交换机 (MPU 模式)",
        "desc.F1060": "H3C SecPath F1060 防火墙",
        "desc.F1090": "H3C SecPath F1090 防火墙",
        "desc.AC": "H3C WX5540H 无线控制器 (MPU 模式)",
        "desc.AP": "H3C WA6320 瘦 AP",
        "desc.PC": "H3C 虚拟 PC（Comware 模拟主机）",
        "desc.DIY": "HCL 可自定义 DIY Comware 设备",
        "desc.OpenWrt": "OpenWrt 22.03 Linux 主机/软路由",
        "desc.Mobile": "HCL 无线终端 STA Linux 虚拟机",
        "desc.Server": "Alpine Linux 3.14 x86_64 服务器",
        "desc.Hub": "内置轻量级二层学习型交换机 / Hub",
        "log.init": "HCL Linux 已就绪。将左侧设备拖拽至画布或双击即可添加。",
        "log.added": "已添加设备 {name} ({model})",
        "log.link_err": "连线失败：{err}",
        "log.cap_write": "正在抓包写入 {path}",
        "log.deleted_node": "已删除设备 {name}",
        "log.error": "错误：{err}",
        "log.launched_term": "已为 {node} 启动外部终端 {term}",
        "log.no_term": "未找到系统终端模拟器；请使用内嵌终端标签或运行：hcl console '{file}' {node}",
        "log.loaded": "已加载拓扑：{path}",
        "log.new_topo": "已创建空白拓扑。",
        "log.saved": "已保存至 {path}",
        "log.saved_as": "已另存为 {path}",
        "cli.col.model": "型号",
        "cli.col.category": "分类",
        "cli.col.kind": "内核类型",
        "cli.col.ram": "内存",
        "cli.col.ports": "端口数",
        "cli.col.notes": "说明",
        "cli.login": "默认登录：{cred}",
        "cli.lang_current": "当前默认语言：{code} ({name})",
        "cli.lang_saved": "默认语言已切换为：{code} ({name})",
        "cli.desktop_installed": "已安装桌面启动器：{path}",
        "cli.desktop_icons": "已安装 {count} 个 hicolor 图标（示例：{sample}）。",
        "cli.desktop_removed": "已移除 {count} 个桌面集成文件。",
    },
}


def tr(key: str, lang: str = "en", **kwargs: Any) -> str:
    """Translate `key` for `lang`, falling back to English then the key itself."""
    norm = normalize_lang(lang) or "en"
    table = TRANSLATIONS.get(norm, TRANSLATIONS["en"])
    template = table.get(key) or TRANSLATIONS["en"].get(key) or key
    return template.format(**kwargs) if kwargs else template


def tr_category(category: str, lang: str = "en") -> str:
    """Translate device palette category."""
    return tr(f"cat.{category}", lang=lang) if f"cat.{category}" in TRANSLATIONS["en"] else category


def tr_model_desc(model_key: str, fallback: str, lang: str = "en") -> str:
    """Translate device model description."""
    k = f"desc.{model_key}"
    return tr(k, lang=lang) if k in TRANSLATIONS["en"] else fallback
