#!/usr/bin/env python3
"""Probe output reports on the Zeebo Boomerang receiver while recording input.

The receiver is a HID device with a 7-byte output report. The official
hid_devices.cfg defines:

    RUMBLE:F3000000000000:RRRRLLLL000000

This probe sends a few candidate packets through /dev/hidraw while capturing
the input reports and evdev events. It is intentionally a one-off diagnostic,
not part of the normal guided capture.
"""
from __future__ import annotations

import argparse
import json
import os
import select
import struct
import sys
import time
from datetime import datetime
from pathlib import Path

EVFMT = struct.Struct("@llHHi")
REPO_ROOT = Path(__file__).resolve().parent.parent


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--hidraw", default="/dev/hidraw1")
    parser.add_argument("--evdev", default="/dev/input/event12")
    parser.add_argument("--duration", type=float, default=41.0)
    parser.add_argument("--out", default="")
    parser.add_argument("--report-size", type=int, default=10)
    args = parser.parse_args()

    if args.out:
        out_path = Path(args.out)
    else:
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        out_path = REPO_ROOT / "captures" / f"output-probe-{stamp}.jsonl"
    out_path.parent.mkdir(parents=True, exist_ok=True)

    # Zeebx trace of Zeebo Sports Queimada shows the game calling
    # IHIDDevice::Rumble(this, 0x300, 0x7800): left=0x300, right=0x7800.
    # The cfg pattern is RUMBLE:F3000000000000:RRRRLLLL000000. We try the four
    # plausible byte layouts for the two 16-bit fields. The user just keeps
    # tilting; each packet is logged with its exact time.
    sends = [
        ("R7800_L0300_BE", 2.0, bytes.fromhex("78000300000000")),
        ("R7800_L0300_LE", 12.0, bytes.fromhex("00780003000000")),
        ("L0300_R7800_BE", 22.0, bytes.fromhex("03007800000000")),
        ("L0300_R7800_LE", 32.0, bytes.fromhex("00030078000000")),
    ]

    try:
        hid_fd = os.open(args.hidraw, os.O_RDWR | os.O_NONBLOCK)
        ev_fd = os.open(args.evdev, os.O_RDONLY | os.O_NONBLOCK)
    except OSError as exc:
        print(json.dumps({"state": "error", "message": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 1

    t0 = time.monotonic()
    tx: list[tuple[float, str, bytes]] = []
    tx_log: list[dict] = []
    hid_count = 0
    ev_count = 0
    next_send = 0
    last_status = 0.0
    status_path = out_path.with_name("status.json")

    def write_status(**data: object) -> None:
        tmp = status_path.with_name(f".{status_path.name}.{os.getpid()}.tmp")
        tmp.write_text(json.dumps({"wall": time.time(), **data}, ensure_ascii=False) + "\n", encoding="utf-8")
        os.chmod(tmp, 0o644)
        os.replace(tmp, status_path)

    with open(out_path, "w", encoding="utf-8") as out:
        out.write(json.dumps({
            "kind": "capture",
            "app": "zeebo-boomerang-output-probe",
            "version": 1,
            "hidraw": args.hidraw,
            "evdev": args.evdev,
            "duration_seconds": args.duration,
            "report_size": args.report_size,
            "sends": [{"label": l, "t": t, "hex": b.hex(), "wire_hex": ("00" + b.hex())} for l, t, b in sends],
            "started_wall": time.time(),
        }, ensure_ascii=False, separators=(",", ":")) + "\n")
        out.flush()
        write_status(state="capturing", elapsed=0.0, hidraw_reports=0, evdev_events=0, out=str(out_path))

        while True:
            elapsed = time.monotonic() - t0
            if elapsed >= args.duration:
                break

            while next_send < len(sends) and elapsed >= sends[next_send][1]:
                label, at, packet = sends[next_send]
                # The Boomerang has an unnumbered output report and no OUT
                # endpoint. hidraw_write() falls back to raw_request() using
                # buf[0] as the report number. Write 8 bytes (leading 0 Report
                # ID) so the kernel emits SET_REPORT wValue=0x0200 and the
                # seven real report bytes.
                wire = b"\x00" + packet
                try:
                    written = os.write(hid_fd, wire)
                    write_err = None
                except OSError as exc:
                    written = -1
                    write_err = str(exc)
                    print(json.dumps({"state": "tx_error", "label": label, "error": write_err}, ensure_ascii=False), file=sys.stderr)
                tx_log.append({"t": round(elapsed, 6), "label": label, "hex": packet.hex(),
                               "wire_hex": wire.hex(), "written": written, "error": write_err})
                tx.append((elapsed, label, packet))
                out.write(json.dumps({"t": round(elapsed, 6), "src": "tx", "label": label, "hex": packet.hex(),
                                      "wire_hex": wire.hex(), "written": written, "error": write_err},
                                     ensure_ascii=False, separators=(",", ":")) + "\n")
                out.flush()
                next_send += 1

            tick = min(0.25, max(0.0, args.duration - elapsed))
            ready, _, _ = select.select([hid_fd, ev_fd], [], [], tick)
            now = round(time.monotonic() - t0, 6)
            for fd in ready:
                if fd == hid_fd:
                    try:
                        data = os.read(hid_fd, 4096)
                    except BlockingIOError:
                        continue
                    if not data:
                        continue
                    for off in range(0, len(data), args.report_size):
                        chunk = data[off:off + args.report_size]
                        if not chunk:
                            break
                        hid_count += 1
                        out.write(json.dumps({"t": now, "src": "hidraw", "len": len(chunk), "hex": chunk.hex()},
                                             ensure_ascii=False, separators=(",", ":")) + "\n")
                elif fd == ev_fd:
                    try:
                        data = os.read(ev_fd, EVFMT.size * 64)
                    except BlockingIOError:
                        continue
                    if not data:
                        continue
                    for off in range(0, len(data) - EVFMT.size + 1, EVFMT.size):
                        sec, usec, typ, code, value = EVFMT.unpack_from(data, off)
                        ev_count += 1
                        out.write(json.dumps({"t": now, "src": "evdev", "type": typ, "code": code, "value": value},
                                             ensure_ascii=False, separators=(",", ":")) + "\n")
            out.flush()
            if time.monotonic() - last_status >= 0.25:
                last_status = time.monotonic()
                write_status(state="capturing", elapsed=round(elapsed, 3), hidraw_reports=hid_count,
                             evdev_events=ev_count, out=str(out_path))

        summary = {
            "kind": "summary",
            "duration_seconds": round(time.monotonic() - t0, 6),
            "hidraw_reports": hid_count,
            "evdev_events": ev_count,
            "sends": tx_log,
            "out": str(out_path),
        }
        out.write(json.dumps(summary, ensure_ascii=False, separators=(",", ":")) + "\n")
        out.flush()
    write_status(state="done", elapsed=round(time.monotonic() - t0, 3), hidraw_reports=hid_count,
                 evdev_events=ev_count, out=str(out_path), sends=tx_log)
    print(json.dumps({"state": "done", "out": str(out_path), "hidraw_reports": hid_count,
                      "evdev_events": ev_count, "sends": tx_log}, ensure_ascii=False))
    os.close(hid_fd)
    os.close(ev_fd)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
