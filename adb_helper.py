"""Minimal ADB + UIAutomator XML helper using Python standard library only."""

from __future__ import annotations

import re
import subprocess
import time
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from typing import Iterable, Optional


BOUNDS_RE = re.compile(r"\[(\d+),(\d+)\]\[(\d+),(\d+)\]")
TIDAL_PACKAGE = "com.aspiro.tidal"
UI_DUMP_PATH = "/data/local/tmp/tidal_uidump.xml"


class AdbError(RuntimeError):
    """Raised when an ADB command fails."""


@dataclass(frozen=True)
class UiNode:
    text: str
    content_desc: str
    resource_id: str
    class_name: str
    clickable: bool
    checked: bool
    enabled: bool
    bounds: tuple[int, int, int, int]
    scrollable: bool = False
    list_item_id: Optional[int] = None

    @property
    def center(self) -> tuple[int, int]:
        x1, y1, x2, y2 = self.bounds
        return ((x1 + x2) // 2, (y1 + y2) // 2)

    @property
    def label(self) -> str:
        return self.text or self.content_desc or self.resource_id


class AdbClient:
    """Thin wrapper around the `adb` CLI for a single target device."""

    def __init__(self, serial: Optional[str] = None, timeout: int = 15) -> None:
        self.serial = serial
        self.timeout = timeout

    def _base_cmd(self) -> list[str]:
        cmd = ["adb"]
        if self.serial:
            cmd.extend(["-s", self.serial])
        return cmd

    def run(self, args: list[str], check: bool = True, timeout: Optional[int] = None) -> str:
        cmd = self._base_cmd() + args
        try:
            proc = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                timeout=timeout or self.timeout,
            )
        except FileNotFoundError as exc:
            raise AdbError(
                "Comando 'adb' não encontrado. Instale com: sudo dnf install android-tools (Fedora) "
                "ou sudo apt install adb (Ubuntu/Debian)."
            ) from exc
        except subprocess.TimeoutExpired as exc:
            raise AdbError(f"Timeout executando: {' '.join(cmd)}") from exc

        if check and proc.returncode != 0:
            err = proc.stderr.strip() or proc.stdout.strip()
            raise AdbError(f"Erro ADB ({proc.returncode}): {err}")
        return proc.stdout

    def shell(self, *args: str, check: bool = True, timeout: Optional[int] = None) -> str:
        return self.run(["shell", *args], check=check, timeout=timeout)

    @staticmethod
    def list_devices() -> list[tuple[str, str]]:
        """Return list of (serial, state) pairs from `adb devices`."""
        try:
            proc = subprocess.run(
                ["adb", "devices"],
                capture_output=True,
                text=True,
                timeout=10,
            )
        except FileNotFoundError as exc:
            raise AdbError(
                "Comando 'adb' não encontrado. Instale com: sudo dnf install android-tools"
            ) from exc

        if proc.returncode != 0:
            raise AdbError(proc.stderr.strip() or "Falha ao listar dispositivos ADB")

        devices: list[tuple[str, str]] = []
        for line in proc.stdout.splitlines()[1:]:
            line = line.strip()
            if not line:
                continue
            parts = line.split()
            if len(parts) >= 2:
                devices.append((parts[0], parts[1]))
        return devices

    def get_screen_size(self) -> tuple[int, int]:
        out = self.shell("wm", "size")
        match = re.search(r"(\d+)x(\d+)", out)
        if not match:
            return (1080, 2400)
        return (int(match.group(1)), int(match.group(2)))

    def is_screen_on(self) -> bool:
        out = self.shell("dumpsys", "power", check=False)
        return "mWakefulness=Awake" in out or "Display Power: state=ON" in out

    def wake_screen(self) -> None:
        if not self.is_screen_on():
            self.shell("input", "keyevent", "KEYCODE_WAKEUP")
            time.sleep(0.8)

    def launch_app(self, package: str = TIDAL_PACKAGE) -> None:
        self.shell(
            "monkey",
            "-p",
            package,
            "-c",
            "android.intent.category.LAUNCHER",
            "1",
        )

    def tap(self, x: int, y: int) -> None:
        self.shell("input", "tap", str(x), str(y))

    def tap_node(self, node: UiNode) -> None:
        x, y = node.center
        self.tap(x, y)

    def swipe(self, x1: int, y1: int, x2: int, y2: int, duration_ms: int = 450) -> None:
        self.shell(
            "input",
            "swipe",
            str(x1),
            str(y1),
            str(x2),
            str(y2),
            str(duration_ms),
        )

    def back(self) -> None:
        self.shell("input", "keyevent", "KEYCODE_BACK")

    def dump_ui(self, retries: int = 3) -> list[UiNode]:
        last_err: Optional[Exception] = None
        for _ in range(retries):
            try:
                self.shell("uiautomator", "dump", UI_DUMP_PATH, timeout=20)
                xml_data = self.run(["exec-out", "cat", UI_DUMP_PATH], timeout=15)
                if "<hierarchy" not in xml_data:
                    time.sleep(0.5)
                    continue
                return parse_ui_xml(xml_data)
            except Exception as exc:  # noqa: BLE001
                last_err = exc
                time.sleep(0.6)
        raise AdbError(f"Não foi possível capturar a árvore de UI: {last_err}")


def parse_ui_xml(xml_data: str) -> list[UiNode]:
    """Parse Android UIAutomator XML into a flat list of UiNode objects."""
    start = xml_data.find("<?xml")
    if start == -1:
        start = xml_data.find("<hierarchy")
    if start > 0:
        xml_data = xml_data[start:]

    root = ET.fromstring(xml_data)
    nodes: list[UiNode] = []
    next_item_id = 0

    def walk(
        elem: ET.Element,
        parent_scrollable: bool,
        current_item_id: Optional[int],
    ) -> None:
        nonlocal next_item_id
        is_scrollable = elem.attrib.get("scrollable", "false") == "true"

        # Each direct child of a scrollable container represents a list row/item.
        item_id = current_item_id
        if parent_scrollable and item_id is None:
            item_id = next_item_id
            next_item_id += 1

        bounds_str = elem.attrib.get("bounds", "")
        match = BOUNDS_RE.match(bounds_str)
        if match:
            bounds = (
                int(match.group(1)),
                int(match.group(2)),
                int(match.group(3)),
                int(match.group(4)),
            )
            nodes.append(
                UiNode(
                    text=elem.attrib.get("text", "").strip(),
                    content_desc=elem.attrib.get("content-desc", "").strip(),
                    resource_id=elem.attrib.get("resource-id", "").strip(),
                    class_name=elem.attrib.get("class", "").strip(),
                    clickable=elem.attrib.get("clickable", "false") == "true",
                    checked=elem.attrib.get("checked", "false") == "true",
                    enabled=elem.attrib.get("enabled", "true") == "true",
                    bounds=bounds,
                    scrollable=is_scrollable,
                    list_item_id=item_id,
                )
            )

        for child in elem:
            walk(child, is_scrollable, item_id)

    walk(root, False, None)
    return nodes


def find_node(
    nodes: Iterable[UiNode],
    *,
    texts: Iterable[str] = (),
    exact: bool = False,
    resource_id_contains: Optional[str] = None,
    min_y: int = 0,
    max_y: Optional[int] = None,
) -> Optional[UiNode]:
    """Find the first matching UI node by text/content-desc or resource-id."""
    targets = [t.lower() for t in texts]
    for node in nodes:
        _, y1, _, y2 = node.bounds
        cy = (y1 + y2) // 2
        if cy < min_y or (max_y is not None and cy > max_y):
            continue

        if resource_id_contains and resource_id_contains.lower() in node.resource_id.lower():
            return node

        haystacks = [node.text.lower(), node.content_desc.lower()]
        for target in targets:
            if exact:
                if target in haystacks:
                    return node
            else:
                if any(target in h for h in haystacks if h):
                    return node
    return None
