#!/usr/bin/env python3
"""Capture helper for the Zeebo Boomerang guided-capture GUI.

The GUI runs as the desktop user. This helper is started through pkexec only
because /dev/hidraw* is normally 0600 root:root. It opens the already selected
hidraw and evdev nodes, waits for the GUI to write a "start" marker, then
records both streams to one JSONL file.

It can optionally write one initialization output report (the Boomerang needs
the console's 7-byte report to start sending accelerometer data) and otherwise
does not require any Python package outside the standard library.
"""
from __future__ import annotations

import argparse
import json
import os
import select
import struct
import sys
import time
from pathlib import Path

EVFMT = struct.Struct("@llHHi")
DEFAULT_REPORT_SIZE = 10


def atomic_write_json(path: Path, data: dict) -> None:
    """Write status atomically so the unprivileged GUI never sees a half file."""
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False, separators=(",", ":"))
        fh.write("\n")
    os.chmod(tmp, 0o644)
    os.replace(tmp, path)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--hidraw", required=True, help="hidraw node, e.g. /dev/hidraw1")
    parser.add_argument("--evdev", required=True, help="evdev node, e.g. /dev/input/event12")
    parser.add_argument("--out", required=True, help="output JSONL path")
    parser.add_argument("--control-dir", required=True, help="directory for start/stop/status files")
    parser.add_argument("--duration", type=float, required=True, help="capture duration in seconds")
    parser.add_argument("--report-size", type=int, default=DEFAULT_REPORT_SIZE)
    parser.add_argument("--init-output", default="",
                        help="hex bytes written to hidraw after start (include the leading Report ID 00 byte)")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    out_path = Path(args.out)
    control_dir = Path(args.control_dir)
    status_path = control_dir / "status.json"
    start_path = control_dir / "start"
    stop_path = control_dir / "stop"
    control_dir.mkdir(parents=True, exist_ok=True)

    def status(state: str, **extra: object) -> None:
        atomic_write_json(status_path, {"state": state, "wall": time.time(), **extra})

    try:
        hid_fd = os.open(args.hidraw, os.O_RDWR | os.O_NONBLOCK)
        ev_fd = os.open(args.evdev, os.O_RDONLY | os.O_NONBLOCK)
    except OSError as exc:
        status("error", message=f"não foi possível abrir os dispositivos: {exc}")
        print(json.dumps({"state": "error", "message": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 1

    # The GUI waits for this state, shows the "wake the controller" prelude,
    # then creates the start marker.
    status("waiting_start", hidraw=args.hidraw, evdev=args.evdev,
           out=str(out_path), duration=args.duration, report_size=args.report_size)

    wait_deadline = time.monotonic() + 120.0
    while not start_path.exists():
        if stop_path.exists():
            status("cancelled", message="cancelado antes do início")
            os.close(hid_fd)
            os.close(ev_fd)
            return 0
        if time.monotonic() >= wait_deadline:
            status("error", message="tempo esgotado aguardando o início da captura")
            os.close(hid_fd)
            os.close(ev_fd)
            return 1
        time.sleep(0.05)

    out_path.parent.mkdir(parents=True, exist_ok=True)
    started_wall = time.time()
    t0 = time.monotonic()
    hid_count = 0
    ev_count = 0
    last_status = 0.0
    last_hex = ""
    stopped_early = False

    try:
        with open(out_path, "w", encoding="utf-8") as out:
            header = {
                "kind": "capture",
                "app": "zeebo-boomerang-guided",
                "version": 1,
                "hidraw": args.hidraw,
                "evdev": args.evdev,
                "duration_seconds": args.duration,
                "report_size": args.report_size,
                "init_output": args.init_output or None,
                "started_wall": started_wall,
            }
            out.write(json.dumps(header, ensure_ascii=False, separators=(",", ":")) + "\n")
            out.flush()
            status("capturing", elapsed=0.0, duration=args.duration,
                   hidraw_reports=0, evdev_events=0, last_hex="")

            if args.init_output:
                wire = bytes.fromhex(args.init_output.replace(" ", ""))
                try:
                    written = os.write(hid_fd, wire)
                    tx_error = None
                except OSError as exc:
                    written = -1
                    tx_error = str(exc)
                out.write(json.dumps({
                    "t": 0.0, "src": "tx", "hex": wire.hex(), "written": written,
                    "error": tx_error,
                }, ensure_ascii=False, separators=(",", ":")) + "\n")
                out.flush()

            while True:
                elapsed = time.monotonic() - t0
                if elapsed >= args.duration:
                    break
                if stop_path.exists():
                    stopped_early = True
                    break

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
                        # hidraw returns complete reports. Slice defensively in
                        # case a future kernel returns several in one read.
                        for off in range(0, len(data), args.report_size):
                            chunk = data[off:off + args.report_size]
                            if not chunk:
                                break
                            hid_count += 1
                            last_hex = chunk.hex()
                            row = {"t": now, "src": "hidraw", "len": len(chunk), "hex": last_hex}
                            out.write(json.dumps(row, ensure_ascii=False, separators=(",", ":")) + "\n")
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
                            row = {"t": now, "src": "evdev", "type": typ, "code": code, "value": value}
                            out.write(json.dumps(row, ensure_ascii=False, separators=(",", ":")) + "\n")

                out.flush()
                wall_now = time.monotonic()
                if wall_now - last_status >= 0.25:
                    last_status = wall_now
                    status("capturing", elapsed=round(elapsed, 3), duration=args.duration,
                           hidraw_reports=hid_count, evdev_events=ev_count, last_hex=last_hex)

            ended_wall = time.time()
            summary = {
                "kind": "summary",
                "started_wall": started_wall,
                "ended_wall": ended_wall,
                "duration_seconds": round(time.monotonic() - t0, 6),
                "requested_duration_seconds": args.duration,
                "stopped_early": stopped_early,
                "hidraw_reports": hid_count,
                "evdev_events": ev_count,
                "report_size": args.report_size,
            }
            out.write(json.dumps(summary, ensure_ascii=False, separators=(",", ":")) + "\n")
            out.flush()

        status("done", elapsed=round(time.monotonic() - t0, 3), duration=args.duration,
               hidraw_reports=hid_count, evdev_events=ev_count, stopped_early=stopped_early,
               out=str(out_path), last_hex=last_hex)
        print(json.dumps({"state": "done", "out": str(out_path),
                          "hidraw_reports": hid_count, "evdev_events": ev_count,
                          "stopped_early": stopped_early}, ensure_ascii=False))
        return 0
    except Exception as exc:  # keep an error visible even if the GUI is gone
        status("error", message=str(exc))
        print(json.dumps({"state": "error", "message": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 1
    finally:
        os.close(hid_fd)
        os.close(ev_fd)


if __name__ == "__main__":
    raise SystemExit(main())
