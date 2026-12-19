#!/usr/bin/env python3
"""Compare hidraw output writes with a direct USB SET_REPORT control transfer.

Also saves the usbmon text stream for the receiver bus so the transfers can be
inspected after the fact. Must run as root (pkexec).
"""
from __future__ import annotations

import glob
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import usb.core

PACKET = bytes.fromhex("78000300000000")
PACKET_HEX = PACKET.hex()
REPO_ROOT = Path(__file__).resolve().parent.parent


def find_hidraw() -> str | None:
    for uevent in glob.glob("/sys/class/hidraw/hidraw*/device/uevent"):
        try:
            text = open(uevent, encoding="utf-8", errors="replace").read()
        except OSError:
            continue
        if "HID_ID=0003:000015A2:00000003" in text:
            return "/dev/" + uevent.split("/")[4]
    return None


def find_bus() -> str | None:
    for dev in glob.glob("/sys/bus/usb/devices/*"):
        try:
            vid = open(os.path.join(dev, "idVendor")).read().strip()
            pid = open(os.path.join(dev, "idProduct")).read().strip()
            bus = open(os.path.join(dev, "busnum")).read().strip()
        except OSError:
            continue
        if vid == "15a2" and pid == "0003":
            return bus
    return None


def drain(fd: int) -> bytes:
    out = bytearray()
    while True:
        try:
            data = os.read(fd, 65536)
        except BlockingIOError:
            break
        if not data:
            break
        out.extend(data)
    return bytes(out)


def main() -> int:
    hidraw = find_hidraw()
    bus = find_bus()
    if not hidraw or not bus:
        print(json.dumps({"state": "error", "hidraw": hidraw, "bus": bus}), file=sys.stderr)
        return 2

    mon_path = f"/sys/kernel/debug/usb/usbmon/{bus}u"
    if not os.path.exists(mon_path):
        subprocess.run(["modprobe", "usbmon"], check=False)
    mon_fd = os.open(mon_path, os.O_RDONLY | os.O_NONBLOCK)
    time.sleep(0.2)
    drain(mon_fd)  # discard pre-existing traffic

    results = {"hidraw": None, "control": None, "mon_path": mon_path, "bus": bus, "hidraw_path": hidraw}

    # 1) hidraw output report
    hid_fd = os.open(hidraw, os.O_RDWR | os.O_NONBLOCK)
    t = time.monotonic()
    try:
        w = os.write(hid_fd, PACKET)
        results["hidraw"] = {"written": w, "error": None}
    except OSError as exc:
        results["hidraw"] = {"written": -1, "error": str(exc)}
    time.sleep(1.0)
    phase1 = drain(mon_fd).decode("utf-8", errors="replace")
    results["phase1_payload_lines"] = [ln for ln in phase1.splitlines() if PACKET_HEX in ln.lower()]
    results["phase1_control_lines"] = [ln for ln in phase1.splitlines() if "co:" in ln.lower() or " s 21 " in ln.lower()][:10]
    os.close(hid_fd)

    # 2) direct control transfer SET_REPORT (Output report, report ID 0)
    dev = usb.core.find(idVendor=0x15A2, idProduct=0x0003)
    if dev is None:
        results["control"] = {"error": "device not found by pyusb"}
    else:
        try:
            ret = dev.ctrl_transfer(0x21, 0x09, 0x0200, 0, PACKET, timeout=1500)
            results["control"] = {"returned": ret, "error": None}
        except Exception as exc:  # usb.core.USBError etc.
            results["control"] = {"returned": -1, "error": repr(exc)}
        time.sleep(1.0)
        phase2 = drain(mon_fd).decode("utf-8", errors="replace")
        results["phase2_payload_lines"] = [ln for ln in phase2.splitlines() if PACKET_HEX in ln.lower()]
        results["phase2_control_lines"] = [ln for ln in phase2.splitlines() if "co:" in ln.lower() or " s 21 " in ln.lower()][:10]
    os.close(mon_fd)

    out_path = REPO_ROOT / "captures" / "usbmon-probe.json"
    out_path.write_text(json.dumps(results, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(results, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
