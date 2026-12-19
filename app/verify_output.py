#!/usr/bin/env python3
"""Verify that a hidraw output write really reaches the USB bus.

Runs as root (via pkexec): opens the usbmon text stream for the receiver's bus,
writes one 7-byte output report through hidraw, then prints the USB lines that
contain the report payload or a SET_REPORT control transfer.
"""
from __future__ import annotations

import glob
import json
import os
import subprocess
import sys
import time

OUT_HEX = "78000300000000"
OUT = bytes.fromhex(OUT_HEX)


def find_hidraw() -> str | None:
    for uevent in glob.glob("/sys/class/hidraw/hidraw*/device/uevent"):
        try:
            text = open(uevent, encoding="utf-8", errors="replace").read()
        except OSError:
            continue
        if "HID_ID=0003:000015A2:00000003" in text:
            name = uevent.split("/")[4]
            return f"/dev/{name}"
    return None


def find_bus() -> str | None:
    for dev in glob.glob("/sys/bus/usb/devices/*"):
        try:
            vid = open(os.path.join(dev, "idVendor")).read().strip()
            pid = open(os.path.join(dev, "idProduct")).read().strip()
            busnum = open(os.path.join(dev, "busnum")).read().strip()
        except OSError:
            continue
        if vid == "15a2" and pid == "0003":
            return busnum
    return None


def read_stream(fd: int, buf: bytearray) -> None:
    while True:
        try:
            data = os.read(fd, 65536)
        except BlockingIOError:
            break
        if not data:
            break
        buf.extend(data)


def main() -> int:
    hidraw = find_hidraw()
    bus = find_bus()
    if not hidraw or not bus:
        print(json.dumps({"state": "error", "hidraw": hidraw, "bus": bus}), file=sys.stderr)
        return 1

    path = f"/sys/kernel/debug/usb/usbmon/{bus}u"
    if not os.path.exists(path):
        subprocess.run(["modprobe", "usbmon"], check=False)
    try:
        mon_fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK)
    except OSError as exc:
        print(json.dumps({"state": "error", "path": path, "message": str(exc)}), file=sys.stderr)
        return 1

    buf = bytearray()
    read_stream(mon_fd, buf)  # drain whatever was pending
    time.sleep(0.2)
    buf.clear()
    read_stream(mon_fd, buf)
    buf.clear()

    try:
        hid_fd = os.open(hidraw, os.O_RDWR | os.O_NONBLOCK)
    except OSError as exc:
        print(json.dumps({"state": "error", "hidraw": hidraw, "message": str(exc)}), file=sys.stderr)
        return 1

    t0 = time.monotonic()
    try:
        written = os.write(hid_fd, OUT)
    except OSError as exc:
        written = -1
        err = str(exc)
    else:
        err = None
    time.sleep(1.2)
    read_stream(mon_fd, buf)
    os.close(hid_fd)
    os.close(mon_fd)

    text = buf.decode("utf-8", errors="replace")
    lines = [ln for ln in text.splitlines() if OUT_HEX in ln.lower()]
    set_report = [ln for ln in text.splitlines() if " 09 " in ln and " 02 00 " in ln.lower()]
    print(json.dumps({
        "state": "done",
        "hidraw": hidraw,
        "bus": bus,
        "written": written,
        "error": err,
        "out_hex": OUT_HEX,
        "payload_lines": lines,
        "set_report_candidates": set_report[:20],
        "usbmon_bytes": len(buf),
        "elapsed": round(time.monotonic() - t0, 3),
    }, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
