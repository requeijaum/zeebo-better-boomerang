#!/usr/bin/env python3
"""Continuous read-only capture of the Boomerang receiver until stopped.

Writes raw hidraw input reports and evdev events as timestamped JSONL. Stops
when SIGTERM/SIGINT arrives or when a file named STOP is created in the output
directory (so the unprivileged user can stop it without signalling root).
"""
from __future__ import annotations

import argparse
import json
import os
import select
import signal
import struct
import sys
import time
from pathlib import Path

EVFMT = struct.Struct("@llHHi")
STOP = False
REPO_ROOT = Path(__file__).resolve().parent.parent


def _on_signal(signum, frame):
    global STOP
    STOP = True


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--hidraw", default="/dev/hidraw1")
    parser.add_argument("--evdev", default="/dev/input/event12")
    parser.add_argument("--out", default=str(REPO_ROOT / "captures" / "calibration-live" / "capture.jsonl"))
    parser.add_argument("--report-size", type=int, default=10)
    parser.add_argument("--init-output", default="",
                        help="optional hex bytes written to hidraw after opening (e.g. 0000780003000000)")
    args = parser.parse_args()

    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    status_path = out_path.with_name("status.json")
    stop_path = out_path.with_name("STOP")
    try:
        stop_path.unlink()
    except FileNotFoundError:
        pass

    try:
        hid_fd = os.open(args.hidraw, os.O_RDWR | os.O_NONBLOCK)
        ev_fd = os.open(args.evdev, os.O_RDONLY | os.O_NONBLOCK)
    except OSError as exc:
        print(json.dumps({"state": "error", "message": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 1

    signal.signal(signal.SIGTERM, _on_signal)
    signal.signal(signal.SIGINT, _on_signal)
    t0 = time.monotonic()
    hid_count = 0
    ev_count = 0
    last_status = 0.0

    def write_status(**data: object) -> None:
        tmp = status_path.with_name(f".{status_path.name}.{os.getpid()}.tmp")
        tmp.write_text(json.dumps({"wall": time.time(), **data}, ensure_ascii=False) + "\n", encoding="utf-8")
        os.chmod(tmp, 0o644)
        os.replace(tmp, status_path)

    with open(out_path, "w", encoding="utf-8") as out:
        out.write(json.dumps({
            "kind": "capture",
            "app": "zeebo-boomerang-live-capture",
            "version": 1,
            "hidraw": args.hidraw,
            "evdev": args.evdev,
            "report_size": args.report_size,
            "init_output": args.init_output or None,
            "started_wall": time.time(),
            "out": str(out_path),
            "stop_file": str(stop_path),
        }, ensure_ascii=False, separators=(",", ":")) + "\n")
        out.flush()
        if args.init_output:
            wire = bytes.fromhex(args.init_output.replace(" ", ""))
            try:
                written = os.write(hid_fd, wire)
                tx_error = None
            except OSError as exc:
                written = -1
                tx_error = str(exc)
            out.write(json.dumps({"t": 0.0, "src": "tx", "hex": wire.hex(),
                                  "written": written, "error": tx_error},
                                 ensure_ascii=False, separators=(",", ":")) + "\n")
            out.flush()
        write_status(state="capturing", elapsed=0.0, hidraw_reports=0, evdev_events=0,
                     out=str(out_path), init_output=args.init_output or None)

        while not STOP and not stop_path.exists():
            tick = 0.25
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
            if time.monotonic() - last_status >= 0.5:
                last_status = time.monotonic()
                write_status(state="capturing", elapsed=round(time.monotonic() - t0, 3),
                             hidraw_reports=hid_count, evdev_events=ev_count, out=str(out_path))

        summary = {
            "kind": "summary",
            "duration_seconds": round(time.monotonic() - t0, 6),
            "hidraw_reports": hid_count,
            "evdev_events": ev_count,
            "out": str(out_path),
        }
        out.write(json.dumps(summary, ensure_ascii=False, separators=(",", ":")) + "\n")
        out.flush()
    write_status(state="done", elapsed=round(time.monotonic() - t0, 3),
                 hidraw_reports=hid_count, evdev_events=ev_count, out=str(out_path))
    print(json.dumps({"state": "done", "out": str(out_path), "hidraw_reports": hid_count,
                      "evdev_events": ev_count}, ensure_ascii=False))
    os.close(hid_fd)
    os.close(ev_fd)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
