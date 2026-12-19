#!/usr/bin/env python3
"""Simple guided-capture GUI for the Zeebo Boomerang receiver.

Run as the normal desktop user. The app detects /dev/hidraw1 and
/dev/input/event12, starts app/capture_helper.py through pkexec (the user
authenticates in the system polkit dialog), and displays a timed sequence of
rest/tilt/button instructions while the helper records raw HID reports and
evdev events to a JSONL file under captures/session-<timestamp>/.
"""
from __future__ import annotations

import json
import math
import shutil
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path
import tkinter as tk
from tkinter import messagebox, ttk

APP_DIR = Path(__file__).resolve().parent
PROJECT_DIR = APP_DIR.parent
HELPER = APP_DIR / "capture_helper.py"
CAPTURES_DIR = PROJECT_DIR / "captures"

VID = 0x15A2
PID = 0x0003
PRELUDE_SECONDS = 5.0

STEPS = [
    ("1. Parado, face para cima",
     "Segure o controle parado, com a face dos botões para cima. Não pressione nada.", 4.0),
    ("2. Inclinar para frente",
     "Incline o controle para frente e volte devagar. Não use o direcional.", 4.0),
    ("3. Inclinar para trás",
     "Incline o controle para trás e volte devagar.", 4.0),
    ("4. Inclinar para a esquerda",
     "Incline o controle para a esquerda e volte devagar.", 4.0),
    ("5. Inclinar para a direita",
     "Incline o controle para a direita e volte devagar.", 4.0),
    ("6. Virar de face para baixo",
     "Gire o controle até ficar de face para baixo e volte. Não toque no direcional.", 4.0),
    ("7. Agitar suavemente",
     "Balance o controle algumas vezes, sem tocar no direcional.", 3.0),
    ("8. Botões",
     "Pressione e solte 1, depois 2, depois HOME. Espere um segundo entre eles.", 6.0),
    ("9. Fim",
     "Captura encerrando. Pode soltar o controle.", 2.0),
]
STEP_TOTAL = sum(step[2] for step in STEPS)


def _parse_hid_ids(uevent_text: str) -> tuple[int, int] | None:
    for line in uevent_text.splitlines():
        if line.startswith("HID_ID="):
            parts = line.split("=", 1)[1].split(":")
            if len(parts) == 3:
                try:
                    return int(parts[1], 16), int(parts[2], 16)
                except ValueError:
                    return None
    return None


def detect_devices() -> dict | None:
    """Find the Zeebo Boomerang hidraw and evdev nodes via sysfs."""
    hidraw_node = None
    for sys_hidraw in sorted(Path("/sys/class/hidraw").glob("hidraw*")):
        try:
            uevent = (sys_hidraw / "device" / "uevent").read_text(errors="ignore")
        except OSError:
            continue
        ids = _parse_hid_ids(uevent)
        if ids == (VID, PID):
            node = Path("/dev") / sys_hidraw.name
            if node.exists():
                hidraw_node = str(node)
                break

    evdev_node = None
    evdev_name = None
    for sys_event in sorted(Path("/sys/class/input").glob("event*")):
        dev = sys_event / "device"
        try:
            name = (dev / "name").read_text(errors="ignore").strip()
            vendor = int((dev / "id" / "vendor").read_text().strip(), 16)
            product = int((dev / "id" / "product").read_text().strip(), 16)
        except (OSError, ValueError):
            continue
        if vendor == VID and product == PID:
            node = Path("/dev/input") / sys_event.name
            if node.exists():
                evdev_node = str(node)
                evdev_name = name
                break

    if hidraw_node is None or evdev_node is None:
        return None
    return {
        "hidraw": hidraw_node,
        "evdev": evdev_node,
        "name": evdev_name or "Zeebo Booomerang",
    }


def summarize_capture(path: Path) -> str:
    hid: list[bytes] = []
    ev_count = 0
    summary = None
    try:
        with open(path, encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    row = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if row.get("kind") == "summary":
                    summary = row
                elif row.get("src") == "hidraw":
                    try:
                        hid.append(bytes.fromhex(row["hex"]))
                    except (KeyError, ValueError):
                        pass
                elif row.get("src") == "evdev":
                    ev_count += 1
    except OSError as exc:
        return f"Não foi possível resumir a captura: {exc}"

    lines = [f"Relatórios HID: {len(hid)}", f"Eventos evdev: {ev_count}"]
    if hid:
        width = min(len(x) for x in hid)
        varying = []
        for i in range(width):
            if len({x[i] for x in hid}) > 1:
                varying.append(i)
        lines.append("Bytes do relatório HID: " + str(width))
        lines.append("Bytes que variaram: " + (", ".join(map(str, varying)) if varying else "nenhum"))
        if width == 10:
            lines.append("Bytes 0–6 variaram: " + ("sim" if any(i in varying for i in range(7)) else "não"))
    if summary:
        lines.append("Encerrada antecipadamente: " + ("sim" if summary.get("stopped_early") else "não"))
    if not hid:
        lines.append("Nenhum relatório HID foi gravado (verifique a janela de autenticação e o dispositivo).")
    return "\n".join(lines)


HAT_LABELS = {
    0: "centro",
    1: "↑", 2: "↗", 3: "→", 4: "↘",
    5: "↓", 6: "↙", 7: "←", 8: "↖",
}


def decode_boomerang_report(report: bytes) -> dict:
    """Decode one activated 10-byte Boomerang report.

    Bytes 0-2 are accelerometer X/Y/Z (center 0x80, ~60/g). Bytes 8-9 carry
    the generic HID hat and buttons; byte 3 is the AEEHIDPositionInfo inverted
    button byte. The report is 10 bytes (indices 0..9).
    """
    if len(report) != 10:
        raise ValueError(f"relatório com {len(report)} bytes; esperado 10")
    x, y, z = report[0], report[1], report[2]
    b8, b9 = report[8], report[9]
    buttons: list[str] = []
    for number in range(1, 13):
        if number <= 4:
            pressed = bool(b8 & (1 << (number + 3)))
        else:
            pressed = bool(b9 & (1 << (number - 5)))
        if pressed:
            buttons.append("HOME" if number == 10 else str(number))
    hat = b8 & 0x0F
    return {
        "raw": (x, y, z),
        "g": ((x - 128) / 60.0, (y - 128) / 60.0, (z - 128) / 60.0),
        "buttons": buttons,
        "hat": hat,
        "hat_label": HAT_LABELS.get(hat, f"? ({hat})"),
        "b3": report[3],
        "b8": b8,
        "b9": b9,
        "hex": " ".join(f"{b:02x}" for b in report),
    }


# Stylized boomerang prism in body coordinates: X = length, Y = in-plane
# width, Z = face normal. The apex is at +Y and the two tips at -Y so that
# a face-up controller drawn on screen looks like the physical "A" shape,
# not an upside-down V. The real controller is close to a chevron band.
MODEL_OUTLINE = [
    (-1.25, -0.50), (-0.65, -0.12), (0.00, 0.18),
    (0.65, -0.12), (1.25, -0.50),
    (1.05, -0.72), (0.55, -0.36), (0.00, -0.06),
    (-0.55, -0.36), (-1.05, -0.72),
]
MODEL_THICKNESS = 0.11


def _normalize(v: tuple[float, float, float]) -> tuple[float, float, float]:
    length = math.sqrt(sum(c * c for c in v))
    return tuple(c / length for c in v) if length > 1e-9 else (0.0, 0.0, 0.0)


def _cross(a, b):
    return (a[1] * b[2] - a[2] * b[1],
            a[2] * b[0] - a[0] * b[2],
            a[0] * b[1] - a[1] * b[0])


def _mat_vec(R, v):
    return tuple(sum(R[i][j] * v[j] for j in range(3)) for i in range(3))


def rotation_from_to(a, b):
    """Shortest-arc 3x3 rotation that takes vector a to vector b."""
    a = _normalize(a)
    b = _normalize(b)
    v = _cross(a, b)
    c = max(-1.0, min(1.0, sum(a[i] * b[i] for i in range(3))))
    s = math.sqrt(sum(x * x for x in v))
    if s < 1e-8:
        if c > 0:
            return ((1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0))
        axis = _normalize(_cross(a, (0.0, 0.0, 1.0)))
        if not any(axis):
            axis = _normalize(_cross(a, (1.0, 0.0, 0.0)))
        x, y, z = axis
        return ((2 * x * x - 1, 2 * x * y, 2 * x * z),
                (2 * x * y, 2 * y * y - 1, 2 * y * z),
                (2 * x * z, 2 * y * z, 2 * z * z - 1))
    x, y, z = (v[i] / s for i in range(3))
    K = ((0.0, -z, y), (z, 0.0, -x), (-y, x, 0.0))
    K2 = tuple(tuple(sum(K[i][k] * K[k][j] for k in range(3)) for j in range(3))
               for i in range(3))
    return tuple(tuple((1.0 if i == j else 0.0) + s * K[i][j] + (1.0 - c) * K2[i][j]
                       for j in range(3)) for i in range(3))


class BoomerangCaptureApp(tk.Tk):
    def __init__(self) -> None:
        super().__init__()
        self.title("Zeebo Boomerang — Captura Guiada")
        self.geometry("900x680")
        self.minsize(760, 600)
        self.configure(bg="#f2f4f7")

        self.style = ttk.Style(self)
        try:
            self.style.theme_use("clam")
        except tk.TclError:
            pass
        self.style.configure("TFrame", background="#f2f4f7")
        self.style.configure("TLabel", background="#f2f4f7", foreground="#263238",
                             font=("TkDefaultFont", 10))
        self.style.configure("TLabelframe", background="#f2f4f7")
        self.style.configure("TLabelframe.Label", background="#f2f4f7", foreground="#263238",
                             font=("TkDefaultFont", 11, "bold"))
        self.style.configure("Title.TLabel", background="#f2f4f7", foreground="#17212b",
                             font=("TkDefaultFont", 20, "bold"))
        self.style.configure("Sub.TLabel", background="#f2f4f7", foreground="#52616b",
                             font=("TkDefaultFont", 10))
        self.style.configure("Device.TLabel", background="#f2f4f7", foreground="#52616b",
                             font=("TkDefaultFont", 10))
        self.style.configure("DeviceStatus.TLabel", background="#f2f4f7", foreground="#263238",
                             font=("TkDefaultFont", 10, "bold"))
        self.style.configure("StepTitle.TLabel", background="#ffffff", foreground="#17212b",
                             font=("TkDefaultFont", 17, "bold"))
        self.style.configure("StepBody.TLabel", background="#ffffff", foreground="#263238",
                             font=("TkDefaultFont", 12))
        self.style.configure("Panel.TFrame", background="#ffffff")
        self.style.configure("Muted.TLabel", background="#ffffff", foreground="#66757f",
                             font=("TkDefaultFont", 10))
        self.style.configure("Horizontal.TProgressbar", background="#2f6fed",
                             troughcolor="#d9dee5", bordercolor="#d9dee5",
                             lightcolor="#2f6fed", darkcolor="#2f6fed")
        self.style.configure("Action.TButton", font=("TkDefaultFont", 11, "bold"))

        self.devices: dict | None = None
        self.proc: subprocess.Popen[str] | None = None
        self.session_dir: Path | None = None
        self.control_dir: Path | None = None
        self.out_file: Path | None = None
        self.phase = "idle"
        self.prelude_started_at: float | None = None
        self.sequence_started_at: float | None = None
        self.current_step = -1
        self.last_status: dict = {}
        self.closed = False
        self.cancel_requested = False
        self.monitor_window: MonitorWindow | None = None

        self._build_ui()
        self.protocol("WM_DELETE_WINDOW", self._on_close)
        self.refresh_devices()

    # ---------- UI ----------
    def _build_ui(self) -> None:
        outer = ttk.Frame(self, padding=22)
        outer.pack(fill="both", expand=True)

        ttk.Label(outer, text="Zeebo Boomerang — Captura Guiada", style="Title.TLabel").pack(anchor="w")
        ttk.Label(
            outer,
            text="Captura bruta HID + eventos evdev enquanto você segue as etapas. "
                 "O único uso de root é abrir o /dev/hidraw pelo pkexec.",
            style="Sub.TLabel",
            wraplength=840,
        ).pack(anchor="w", pady=(4, 14))

        device_box = ttk.LabelFrame(outer, text="Dispositivo", padding=12)
        device_box.pack(fill="x", pady=(0, 12))
        self.device_status = ttk.Label(device_box, text="Procurando dispositivo...",
                                       style="DeviceStatus.TLabel")
        self.device_status.grid(row=0, column=0, columnspan=4, sticky="w", pady=(0, 6))
        ttk.Label(device_box, text="hidraw:").grid(row=1, column=0, sticky="w", padx=(0, 6))
        self.hidraw_label = ttk.Label(device_box, text="—")
        self.hidraw_label.grid(row=1, column=1, sticky="w", padx=(0, 22))
        ttk.Label(device_box, text="evdev:").grid(row=1, column=2, sticky="w", padx=(0, 6))
        self.evdev_label = ttk.Label(device_box, text="—")
        self.evdev_label.grid(row=1, column=3, sticky="w")
        self.device_note = ttk.Label(device_box, text="", style="Device.TLabel")
        self.device_note.grid(row=2, column=0, columnspan=4, sticky="w", pady=(6, 0))

        step_box = ttk.LabelFrame(outer, text="Roteiro", padding=14)
        step_box.pack(fill="both", expand=True, pady=(0, 12))
        panel = ttk.Frame(step_box, style="Panel.TFrame", padding=18)
        panel.pack(fill="both", expand=True)
        self.step_counter = ttk.Label(panel, text="Aguardando início", style="Muted.TLabel")
        self.step_counter.pack(anchor="w")
        self.step_title = ttk.Label(panel, text="Pronto para começar", style="StepTitle.TLabel")
        self.step_title.pack(anchor="w", pady=(8, 8))
        self.step_text = ttk.Label(
            panel,
            text="Clique em “Iniciar captura guiada”. Autentique na janela do sistema quando ela aparecer.",
            style="StepBody.TLabel", wraplength=790, justify="left",
        )
        self.step_text.pack(anchor="w", fill="x")
        self.progress = ttk.Progressbar(panel, mode="determinate", maximum=STEP_TOTAL)
        self.progress.pack(fill="x", pady=(18, 6))
        self.time_label = ttk.Label(panel, text="0.0 / 0.0 s", style="Muted.TLabel")
        self.time_label.pack(anchor="w")
        self.live_label = ttk.Label(panel, text="Relatórios HID: 0   •   Eventos evdev: 0",
                                    style="Muted.TLabel")
        self.live_label.pack(anchor="w", pady=(4, 0))

        controls = ttk.Frame(outer)
        controls.pack(fill="x")
        self.start_button = ttk.Button(controls, text="Iniciar captura guiada",
                                       style="Action.TButton", command=self.start_capture)
        self.start_button.pack(side="left")
        self.monitor_button = ttk.Button(controls, text="Monitor ao vivo", command=self.open_monitor)
        self.monitor_button.pack(side="left", padx=(8, 0))
        self.cancel_button = ttk.Button(controls, text="Cancelar captura", command=self.cancel_capture,
                                        state="disabled")
        self.cancel_button.pack(side="left", padx=(8, 0))
        ttk.Button(controls, text="Atualizar dispositivo", command=self.refresh_devices).pack(
            side="left", padx=(8, 0))
        self.status_label = ttk.Label(controls, text="Pronto", style="Device.TLabel")
        self.status_label.pack(side="left", padx=(18, 0))
        self.out_label = ttk.Label(outer, text="", style="Sub.TLabel", wraplength=840)
        self.out_label.pack(anchor="w", pady=(12, 0))

    def refresh_devices(self) -> None:
        if self.proc is not None and self.proc.poll() is None:
            return
        self.devices = detect_devices()
        if self.devices is None:
            if self.phase == "idle":
                self.status_label.configure(text="Sem dispositivo")
            self.device_status.configure(text="● Dispositivo não encontrado", foreground="#b42318")
            self.hidraw_label.configure(text="—")
            self.evdev_label.configure(text="—")
            self.device_note.configure(
                text="Plugue o receiver 15a2:0003 e clique em “Atualizar dispositivo”.")
            self.start_button.configure(state="disabled")
            self.monitor_button.configure(state="disabled")
            return
        if self.phase == "idle":
            self.status_label.configure(text="Pronto")
        self.device_status.configure(text="● Pronto", foreground="#027a48")
        self.hidraw_label.configure(text=self.devices["hidraw"])
        self.evdev_label.configure(text=f"{self.devices['evdev']}  ({self.devices['name']})")
        self.device_note.configure(
            text="O /dev/hidraw é 0600 root:root; o app pedirá autenticação pelo pkexec ao iniciar.")
        self.start_button.configure(state="normal")
        if self.monitor_window is not None and self.monitor_window.is_running():
            self.monitor_button.configure(state="disabled")
        else:
            self.monitor_button.configure(state="normal")

    # ---------- Capture state machine ----------
    def start_capture(self) -> None:
        if self.proc is not None and self.proc.poll() is None:
            return
        if self.monitor_window is not None and self.monitor_window.is_running():
            messagebox.showinfo("Monitor ativo",
                                "Pare o monitor ao vivo antes de iniciar a captura guiada.")
            return
        self.refresh_devices()
        if self.devices is None:
            messagebox.showerror("Dispositivo não encontrado",
                                 "Não encontrei o receiver Zeebo Boomerang (15a2:0003).")
            return
        if not HELPER.exists():
            messagebox.showerror("Helper ausente", f"Arquivo não encontrado: {HELPER}")
            return
        pkexec = shutil.which("pkexec")
        python = shutil.which("python3") or sys.executable
        if not pkexec:
            messagebox.showerror("pkexec ausente",
                                 "Instale o pkexec/polkit ou execute o helper manualmente como root.")
            return

        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        session = CAPTURES_DIR / f"session-{stamp}"
        suffix = 1
        while session.exists():
            suffix += 1
            session = CAPTURES_DIR / f"session-{stamp}-{suffix}"
        control = session / "control"
        try:
            control.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            messagebox.showerror("Não foi possível criar a sessão", str(exc))
            return

        self.session_dir = session
        self.control_dir = control
        self.out_file = session / "capture.jsonl"
        self.last_status = {}
        self.current_step = -1
        self.prelude_started_at = None
        self.sequence_started_at = None
        self.cancel_requested = False
        self.phase = "waiting_auth"

        cmd = [
            pkexec, python, str(HELPER),
            "--hidraw", self.devices["hidraw"],
            "--evdev", self.devices["evdev"],
            "--out", str(self.out_file),
            "--control-dir", str(control),
            "--duration", f"{STEP_TOTAL + 2.0:.1f}",
            "--report-size", "10",
            # 00 (Report ID for Linux's raw_request fallback) + 7-byte
            # activation report 00 78 00 03 00 00 00 (right=0x7800 and
            # left=0x0300, little-endian, as sent by the Zeebo games).
            "--init-output", "0000780003000000",
        ]
        try:
            self.proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        except OSError as exc:
            self._fail(f"não foi possível iniciar o pkexec: {exc}")
            return

        self.start_button.configure(state="disabled")
        self.monitor_button.configure(state="disabled")
        self.cancel_button.configure(state="normal")
        self.progress["value"] = 0
        self.time_label.configure(text="Aguardando autenticação...")
        self.live_label.configure(text="Relatórios HID: 0   •   Eventos evdev: 0")
        self.step_counter.configure(text="Aguardando autenticação")
        self.step_title.configure(text="Autentique para abrir o /dev/hidraw")
        self.step_text.configure(
            text="Vai aparecer a janela de autenticação do KDE/polkit. Digite sua senha somente nela. "
                 "Depois da autenticação, o roteiro começa.")
        self.status_label.configure(text="Aguardando janela de autenticação...")
        self.out_label.configure(text=f"Captura será salva em: {self.out_file}")
        self.after(100, self._poll)

    def _read_status(self) -> dict:
        if not self.control_dir:
            return {}
        path = self.control_dir / "status.json"
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return {}

    def _write_start(self) -> None:
        if not self.control_dir:
            return
        try:
            (self.control_dir / "start").write_text("start\n", encoding="utf-8")
        except OSError as exc:
            self._fail(f"não foi possível iniciar a captura: {exc}")

    def _poll(self) -> None:
        if self.closed:
            return
        if self.phase in ("done", "error", "cancelled", "idle"):
            return

        status = self._read_status()
        if status:
            self.last_status = status
            state = status.get("state")
            if state == "error":
                self._fail(status.get("message", "erro no helper"))
                return
            if state == "cancelled":
                self._set_cancelled()
                return
            if state == "waiting_start" and self.phase == "waiting_auth":
                self._begin_prelude()
            if state == "capturing":
                self._update_live(status)
            if state == "done" and self.phase in ("finishing", "steps", "prelude"):
                self._finish(status)
                return

        if self.phase == "prelude" and self.prelude_started_at is not None:
            elapsed = time.monotonic() - self.prelude_started_at
            left = max(0.0, PRELUDE_SECONDS - elapsed)
            self.time_label.configure(text=f"Pré-roteiro: {left:.1f} s")
            if elapsed >= PRELUDE_SECONDS:
                self._write_start()
                self.phase = "steps"
                self.sequence_started_at = time.monotonic()
                self.current_step = -1
                self.step_counter.configure(text="Capturando")
                self.status_label.configure(text="Capturando — siga as instruções.")

        if self.phase == "steps" and self.sequence_started_at is not None:
            elapsed = time.monotonic() - self.sequence_started_at
            self.progress["value"] = min(STEP_TOTAL, elapsed)
            self.time_label.configure(text=f"{min(STEP_TOTAL, elapsed):.1f} / {STEP_TOTAL:.1f} s")
            step_index = self._step_at(elapsed)
            if step_index != self.current_step:
                self.current_step = step_index
                title, body, _ = STEPS[step_index]
                self.step_counter.configure(text=f"Etapa {step_index + 1} de {len(STEPS)}")
                self.step_title.configure(text=title)
                self.step_text.configure(text=body)
            if elapsed >= STEP_TOTAL:
                self.phase = "finishing"
                self.step_counter.configure(text="Finalizando")
                self.step_title.configure(text="Captura encerrando")
                self.step_text.configure(text="Aguarde o helper fechar o arquivo e gravar o resumo.")
                self.progress["value"] = STEP_TOTAL
                self.time_label.configure(text="Finalizando...")

        if self.proc is not None:
            returncode = self.proc.poll()
            if returncode is not None and self.phase not in ("done", "error", "cancelled"):
                # The helper may have written a final status just before exit.
                status = self._read_status()
                if status.get("state") == "done":
                    self._finish(status)
                    return
                if status.get("state") == "error":
                    self._fail(status.get("message", "erro no helper"))
                    return
                if returncode == 126:
                    self._fail("autenticação cancelada ou recusada (pkexec retornou 126).")
                elif returncode == 127:
                    self._fail("não há agente polkit para pedir a senha (pkexec retornou 127).")
                elif returncode == 0:
                    self._set_cancelled()
                else:
                    stderr = ""
                    try:
                        stderr = (self.proc.stderr.read() if self.proc.stderr else "").strip()
                    except OSError:
                        pass
                    self._fail(stderr or f"o helper terminou com código {returncode}.")
                return

        self.after(100, self._poll)

    @staticmethod
    def _step_at(elapsed: float) -> int:
        acc = 0.0
        for i, (_, _, seconds) in enumerate(STEPS):
            acc += seconds
            if elapsed < acc:
                return i
        return len(STEPS) - 1

    def _begin_prelude(self) -> None:
        self.phase = "prelude"
        self.prelude_started_at = time.monotonic()
        self.step_counter.configure(text="Pré-roteiro")
        self.step_title.configure(text="Acorde o controle")
        self.step_text.configure(
            text="O /dev/hidraw foi aberto. Pressione 1, depois 2, depois HOME para acordar o Boomerang. "
                 "A captura guiada começa em instantes; deixe o receiver plugado.")
        self.status_label.configure(text="Dispositivo pronto. Prepare o controle...")

    def _update_live(self, status: dict) -> None:
        reports = status.get("hidraw_reports", 0)
        events = status.get("evdev_events", 0)
        elapsed = status.get("elapsed", 0.0)
        self.live_label.configure(
            text=f"Relatórios HID: {reports}   •   Eventos evdev: {events}   •   t={elapsed:.1f} s")
        if self.phase == "finishing":
            self.status_label.configure(text="Capturando — finalizando...")

    def _finish(self, status: dict) -> None:
        self.phase = "done"
        self.start_button.configure(state="normal")
        self.cancel_button.configure(state="disabled")
        stopped = bool(status.get("stopped_early"))
        if stopped:
            self.step_counter.configure(text="Captura encerrada")
            self.step_title.configure(text="Captura interrompida")
            self.step_text.configure(text="A captura foi interrompida e o arquivo parcial foi salvo.")
            self.status_label.configure(text="Interrompida.")
        else:
            self.step_counter.configure(text="Captura concluída")
            self.step_title.configure(text="Captura salva")
            self.step_text.configure(text="A captura terminou. O arquivo e o resumo estão abaixo.")
            self.status_label.configure(text="Concluída.")
        self.progress["value"] = STEP_TOTAL
        self.time_label.configure(text="Encerrada" if stopped else "Concluída")
        self.out_label.configure(text=f"Arquivo: {self.out_file}")
        summary = summarize_capture(self.out_file) if self.out_file else ""
        if summary:
            self.live_label.configure(text=summary.splitlines()[0] + "   •   " + summary.splitlines()[1])
            self.step_text.configure(text=summary)
        # refresh can change event numbers after re-enumeration
        if self.proc is not None:
            if self.proc.stdout:
                self.proc.stdout.close()
            if self.proc.stderr:
                self.proc.stderr.close()
        self.proc = None
        self.refresh_devices()
        if summary:
            title = "Captura interrompida" if stopped else "Captura concluída"
            messagebox.showinfo(title, f"{summary}\n\nArquivo:\n{self.out_file}")

    def _fail(self, message: str) -> None:
        self.phase = "error"
        self.start_button.configure(state="normal")
        if self.devices is not None:
            self.monitor_button.configure(state="normal")
        self.cancel_button.configure(state="disabled")
        self.step_counter.configure(text="Erro")
        self.step_title.configure(text="Não foi possível concluir a captura")
        self.step_text.configure(text=message)
        self.status_label.configure(text="Erro.")
        if self.proc is not None:
            try:
                if self.proc.poll() is None:
                    if self.control_dir:
                        (self.control_dir / "stop").write_text("stop\n", encoding="utf-8")
            except OSError:
                pass
        messagebox.showerror("Erro na captura", message)

    def _set_cancelled(self) -> None:
        self.phase = "cancelled"
        self.start_button.configure(state="normal")
        if self.devices is not None:
            self.monitor_button.configure(state="normal")
        self.cancel_button.configure(state="disabled")
        self.step_counter.configure(text="Cancelada")
        self.step_title.configure(text="Captura cancelada")
        self.step_text.configure(text="Nenhum arquivo de captura final foi gerado.")
        self.status_label.configure(text="Cancelada.")
        self.proc = None

    def cancel_capture(self) -> None:
        if self.phase in ("idle", "done", "error", "cancelled"):
            return
        self.cancel_requested = True
        if self.control_dir:
            try:
                (self.control_dir / "stop").write_text("stop\n", encoding="utf-8")
            except OSError:
                pass
        self.cancel_button.configure(state="disabled")
        self.status_label.configure(text="Cancelando... (se houver diálogo de senha aberto, feche-o).")

    def open_monitor(self) -> None:
        if self.proc is not None and self.proc.poll() is None:
            messagebox.showinfo("Captura guiada ativa",
                                "Termine ou cancele a captura guiada antes de abrir o monitor.")
            return
        if self.monitor_window is not None:
            try:
                self.monitor_window.deiconify()
                self.monitor_window.lift()
                self.monitor_window.focus_set()
            except tk.TclError:
                self.monitor_window = None
            else:
                return
        self.refresh_devices()
        if self.devices is None:
            messagebox.showerror("Dispositivo não encontrado",
                                 "Não encontrei o receiver Zeebo Boomerang (15a2:0003).")
            return
        self.monitor_window = MonitorWindow(self)

    def set_monitor_active(self, active: bool) -> None:
        if active:
            self.start_button.configure(state="disabled")
            self.monitor_button.configure(state="disabled")
        else:
            if self.devices is not None:
                self.start_button.configure(state="normal")
                self.monitor_button.configure(state="normal")

    def _on_close(self) -> None:
        self.closed = True
        if self.monitor_window is not None:
            try:
                self.monitor_window.close()
            except Exception:
                pass
            self.monitor_window = None
        if self.control_dir and self.phase not in ("done", "cancelled", "error"):
            try:
                (self.control_dir / "stop").write_text("stop\n", encoding="utf-8")
            except OSError:
                pass
        self.destroy()


class MonitorWindow(tk.Toplevel):
    """Live Boomerang accelerometer/button monitor with continuous JSONL log."""

    def __init__(self, app: BoomerangCaptureApp) -> None:
        super().__init__(app)
        self.app = app
        self.title("Zeebo Boomerang — Monitor ao Vivo")
        self.geometry("900x870")
        self.minsize(760, 760)
        self.configure(bg="#f2f4f7")
        self.proc: subprocess.Popen[str] | None = None
        self.session_dir: Path | None = None
        self.control_dir: Path | None = None
        self.capture_file: Path | None = None
        self.file_pos = 0
        self.line_buf = b""
        self.phase = "idle"
        self.last_status: dict = {}
        self.closed = False
        self.g_smooth: tuple[float, float, float] | None = None
        self.calibration_active = False
        self._build_ui()
        self.protocol("WM_DELETE_WINDOW", self.close)
        self._launch()
        self.after(100, self._poll)

    # ---------- UI ----------
    def _build_ui(self) -> None:
        outer = ttk.Frame(self, padding=18)
        outer.pack(fill="both", expand=True)

        ttk.Label(outer, text="Monitor ao vivo — Boomerang", style="Title.TLabel").pack(anchor="w")
        ttk.Label(
            outer,
            text="Acelerômetro X/Y/Z (bytes 0–2) e botões em tempo real. "
                 "O helper grava o log JSONL continuamente para análise posterior.",
            style="Sub.TLabel", wraplength=720,
        ).pack(anchor="w", pady=(4, 10))

        axis_box = ttk.LabelFrame(outer, text="Acelerômetro (centro 0x80, ~60 unidades/g)", padding=10)
        axis_box.pack(fill="x")
        panel = tk.Frame(axis_box, bg="#ffffff", highlightbackground="#d9dee5", highlightthickness=1)
        panel.pack(fill="x")
        self.axis_value_labels: list[tk.Label] = []
        self.axis_bars: list[ttk.Progressbar] = []
        for name in ("X", "Y", "Z"):
            row = tk.Frame(panel, bg="#ffffff")
            row.pack(fill="x", padx=12, pady=5)
            tk.Label(row, text=name, width=2, anchor="w", bg="#ffffff", fg="#17212b",
                     font=("TkFixedFont", 15, "bold")).pack(side="left")
            value = tk.Label(row, text=f"{name}: —", width=28, anchor="w", bg="#ffffff",
                             fg="#263238", font=("TkFixedFont", 13))
            value.pack(side="left", padx=(2, 10))
            bar = ttk.Progressbar(row, mode="determinate", maximum=255, length=280)
            bar.pack(side="left", fill="x", expand=True)
            self.axis_value_labels.append(value)
            self.axis_bars.append(bar)

        viz_box = ttk.LabelFrame(outer, text="Boomerang 3D (orientação estimada pela gravidade)", padding=8)
        viz_box.pack(fill="x", pady=(10, 0))
        self.view = tk.Canvas(viz_box, height=230, bg="#ffffff",
                              highlightbackground="#d9dee5", highlightthickness=1)
        self.view.pack(fill="x")
        self.view.bind("<Configure>", lambda _e: self._draw_model())

        buttons_box = ttk.LabelFrame(outer, text="Botões e direcional", padding=10)
        buttons_box.pack(fill="x", pady=(10, 0))
        self.buttons_label = tk.Label(buttons_box, text="Pressionados: nenhum", bg="#f2f4f7",
                                      fg="#17212b", font=("TkDefaultFont", 13, "bold"),
                                      anchor="w", justify="left")
        self.buttons_label.pack(anchor="w", fill="x")
        self.dpad_label = tk.Label(buttons_box, text="Direcional: centro", bg="#f2f4f7",
                                   fg="#17212b", font=("TkDefaultFont", 13, "bold"), anchor="w")
        self.dpad_label.pack(anchor="w", pady=(4, 0))
        self.calibration_label = tk.Label(
            buttons_box, text="Calibração: não detectada (segure 1+2 ao ligar)",
            bg="#f2f4f7", fg="#52616b", font=("TkDefaultFont", 11, "bold"), anchor="w")
        self.calibration_label.pack(anchor="w", pady=(6, 0))

        raw_box = ttk.LabelFrame(outer, text="Relatório bruto e log", padding=10)
        raw_box.pack(fill="x", pady=(10, 0))
        self.raw_label = tk.Label(raw_box, text="Aguardando relatórios...", bg="#f2f4f7",
                                  fg="#263238", font=("TkFixedFont", 10), anchor="w", justify="left")
        self.raw_label.pack(anchor="w", fill="x")
        self.counts_label = ttk.Label(raw_box, text="Relatórios HID: 0   •   Eventos evdev: 0   •   t=0.0 s",
                                      style="Device.TLabel")
        self.counts_label.pack(anchor="w", pady=(6, 0))
        self.log_label = ttk.Label(raw_box, text="", style="Device.TLabel", wraplength=710)
        self.log_label.pack(anchor="w", pady=(4, 0))

        controls = ttk.Frame(outer)
        controls.pack(fill="x", pady=(12, 0))
        self.stop_button = ttk.Button(controls, text="Parar monitor", command=self.stop)
        self.stop_button.pack(side="left")
        ttk.Button(controls, text="Fechar", command=self.close).pack(side="left", padx=(8, 0))
        self.status_label = ttk.Label(controls, text="", style="Device.TLabel")
        self.status_label.pack(side="left", padx=(18, 0))

    # ---------- helper lifecycle ----------
    def _launch(self) -> None:
        if not HELPER.exists():
            self._fail(f"Helper ausente: {HELPER}")
            return
        pkexec = shutil.which("pkexec")
        python = shutil.which("python3") or sys.executable
        if not pkexec:
            self._fail("pkexec ausente; instale polkit ou rode o helper manualmente.")
            return
        if self.app.devices is None:
            self._fail("Receiver Zeebo Boomerang (15a2:0003) não encontrado.")
            return
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        session = CAPTURES_DIR / f"monitor-{stamp}"
        suffix = 1
        while session.exists():
            suffix += 1
            session = CAPTURES_DIR / f"monitor-{stamp}-{suffix}"
        control = session / "control"
        try:
            control.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            self._fail(f"Não foi possível criar a sessão do monitor: {exc}")
            return
        self.session_dir = session
        self.control_dir = control
        self.capture_file = session / "capture.jsonl"
        cmd = [
            pkexec, python, str(HELPER),
            "--hidraw", self.app.devices["hidraw"],
            "--evdev", self.app.devices["evdev"],
            "--out", str(self.capture_file),
            "--control-dir", str(control),
            "--duration", "3600.0",
            "--report-size", "10",
            "--init-output", "0000780003000000",
        ]
        try:
            self.proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        except OSError as exc:
            self._fail(f"Não foi possível iniciar o pkexec: {exc}")
            return
        self.phase = "waiting_auth"
        self.app.set_monitor_active(True)
        self.status_label.configure(text="Aguardando autenticação do pkexec...")
        self.log_label.configure(text=f"Log: {self.capture_file}")

    def _read_status(self) -> dict:
        if not self.control_dir:
            return {}
        try:
            return json.loads((self.control_dir / "status.json").read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return {}

    def _write_start(self) -> None:
        if self.control_dir:
            try:
                (self.control_dir / "start").write_text("start\n", encoding="utf-8")
            except OSError:
                pass

    def _write_stop(self) -> None:
        if self.control_dir:
            try:
                (self.control_dir / "stop").write_text("stop\n", encoding="utf-8")
            except OSError:
                pass

    def is_running(self) -> bool:
        return (not self.closed and self.proc is not None
                and self.proc.poll() is None and self.phase not in ("done", "error"))

    # ---------- live data ----------
    def _update_counts(self, status: dict) -> None:
        reports = status.get("hidraw_reports", 0)
        events = status.get("evdev_events", 0)
        elapsed = status.get("elapsed", 0.0)
        self.counts_label.configure(
            text=f"Relatórios HID: {reports}   •   Eventos evdev: {events}   •   t={elapsed:.1f} s")

    def _consume_new_rows(self) -> None:
        if self.capture_file is None:
            return
        try:
            with open(self.capture_file, "rb") as fh:
                fh.seek(self.file_pos)
                chunk = fh.read()
                self.file_pos = fh.tell()
        except OSError:
            return
        if not chunk:
            return
        self.line_buf += chunk
        parts = self.line_buf.split(b"\n")
        self.line_buf = parts.pop()
        pending_report: bytes | None = None
        for raw in parts:
            raw = raw.strip()
            if not raw:
                continue
            try:
                row = json.loads(raw.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError):
                continue
            src = row.get("src")
            if src == "hidraw":
                try:
                    pending_report = bytes.fromhex(row["hex"])
                except (KeyError, ValueError):
                    pass
            elif src == "tx":
                self.status_label.configure(
                    text=f"Ativação enviada: {row.get('written', '?')} bytes")
        if pending_report is not None:
            self._show_report(pending_report)

    def _show_report(self, report: bytes) -> None:
        try:
            d = decode_boomerang_report(report)
        except ValueError:
            return
        for i, name in enumerate(("X", "Y", "Z")):
            raw = d["raw"][i]
            g = d["g"][i]
            self.axis_value_labels[i].configure(text=f"{name}: {raw:3d}  ({g:+.2f} g)")
            self.axis_bars[i]["value"] = raw
        buttons = ", ".join(d["buttons"]) if d["buttons"] else "nenhum"
        self.buttons_label.configure(text=f"Pressionados: {buttons}")
        self.dpad_label.configure(text=f"Direcional: {d['hat_label']}   (hat={d['hat']})")
        self._update_calibration_indicator(d["buttons"])
        self.raw_label.configure(
            text=f"{d['hex']}   b3={d['b3']:02x} b8={d['b8']:02x} b9={d['b9']:02x}")
        self._update_orientation(d["raw"])

    def _update_calibration_indicator(self, buttons: list[str]) -> None:
        active = "1" in buttons and "2" in buttons
        if active and not self.calibration_active:
            self._write_calibration_marker("start")
        elif not active and self.calibration_active:
            self._write_calibration_marker("end")
        self.calibration_active = active
        if active:
            self.calibration_label.configure(
                text="CALIBRAÇÃO EM ANDAMENTO (1+2 pressionados)", fg="#b42318")
        else:
            self.calibration_label.configure(
                text="Calibração: não detectada (segure 1+2 ao ligar)", fg="#52616b")

    def _write_calibration_marker(self, event: str) -> None:
        if self.session_dir is None:
            return
        path = self.session_dir / "calibration-markers.jsonl"
        record = {
            "wall": time.time(),
            "elapsed": self.last_status.get("elapsed"),
            "event": event,
        }
        try:
            with open(path, "a", encoding="utf-8") as fh:
                fh.write(json.dumps(record, ensure_ascii=False, separators=(",", ":")) + "\n")
        except OSError:
            pass

    def _update_orientation(self, raw: tuple[int, int, int]) -> None:
        v = (raw[0] - 128.0, raw[1] - 128.0, raw[2] - 128.0)
        length = math.sqrt(sum(c * c for c in v))
        if length < 5.0:
            return
        g = tuple(c / length for c in v)
        if self.g_smooth is None:
            self.g_smooth = g  # type: ignore[assignment]
        else:
            mixed = tuple(0.80 * self.g_smooth[i] + 0.20 * g[i] for i in range(3))
            self.g_smooth = _normalize(mixed)  # type: ignore[assignment]
        self._draw_model()

    def _draw_model(self) -> None:
        if self.closed:
            return
        canvas = self.view
        try:
            w = canvas.winfo_width()
            h = canvas.winfo_height()
        except tk.TclError:
            return
        if w < 20 or h < 20:
            return
        canvas.delete("all")
        if self.g_smooth is None:
            canvas.create_text(w / 2, h / 2, text="Aguardando dados do acelerômetro...",
                               fill="#66757f", font=("TkDefaultFont", 11))
            return

        # The accelerometer gives the "up" direction in body coordinates.
        # Rotate the model so that direction points to world +Y; yaw is not
        # observable with an accelerometer, so use the shortest arc.
        R = rotation_from_to(self.g_smooth, (0.0, 1.0, 0.0))
        alpha = math.radians(24.0)
        ca, sa = math.cos(alpha), math.sin(alpha)

        def xform(p):
            x, y, z = _mat_vec(R, p)
            # Camera pitched slightly downward: horizontal face-up boards
            # remain visible instead of collapsing to a line.
            return x, y * ca - z * sa, z * ca + y * sa

        t = MODEL_THICKNESS
        outline = MODEL_OUTLINE
        n = len(outline)
        top = [xform((x, y, t)) for x, y in outline]
        bottom = [xform((x, y, -t)) for x, y in outline]
        faces = [
            (sum(p[2] for p in top) / n, top, "#3b82f6", "#1d4ed8"),
            (sum(p[2] for p in bottom) / n, list(reversed(bottom)), "#1e3a8a", "#172554"),
        ]
        for i in range(n):
            j = (i + 1) % n
            quad = [top[i], top[j], bottom[j], bottom[i]]
            faces.append((sum(p[2] for p in quad) / 4.0, quad, "#2563eb", "#1e3a8a"))
        faces.sort(key=lambda item: item[0])

        # Fit the projected model inside the canvas for any orientation, so
        # tilting near the edge does not crop the boomerang.
        focal = 5.0
        projected_units: list[tuple[float, float]] = []
        all_points = [p for _depth, pts, _fill, _edge in faces for p in pts]
        for x, y, z in all_points:
            depth = max(0.5, focal - z)
            k = focal / depth
            projected_units.append((x * k, y * k))
        min_x = min(p[0] for p in projected_units)
        max_x = max(p[0] for p in projected_units)
        min_y = min(p[1] for p in projected_units)
        max_y = max(p[1] for p in projected_units)
        span_x = max(max_x - min_x, 1e-6)
        span_y = max(max_y - min_y, 1e-6)
        scale = min(w * 0.86 / span_x, h * 0.86 / span_y)
        mid_x = (min_x + max_x) / 2.0
        mid_y = (min_y + max_y) / 2.0

        def project(p):
            x, y, z = p
            depth = max(0.5, focal - z)
            k = focal / depth
            return (w / 2.0 + (x * k - mid_x) * scale,
                    h / 2.0 - (y * k - mid_y) * scale)

        for _depth, pts, fill, edge in faces:
            coords: list[float] = []
            for p in pts:
                sx, sy = project(p)
                coords.extend((sx, sy))
            canvas.create_polygon(coords, fill=fill, outline=edge, width=1)

    # ---------- polling / lifecycle ----------
    def _poll(self) -> None:
        if self.closed or self.phase == "error":
            return
        status = self._read_status()
        if status:
            self.last_status = status
            state = status.get("state")
            if state == "error":
                self._fail(status.get("message", "erro no helper"))
                return
            if state == "cancelled":
                self._finish(status)
                return
            if state == "waiting_start" and self.phase == "waiting_auth":
                self._write_start()
                self.phase = "capturing"
                self.status_label.configure(text="Capturando...")
            if state == "capturing":
                if self.phase == "waiting_auth":
                    self.phase = "capturing"
                self._update_counts(status)
            if state == "done":
                self._consume_new_rows()
                self._finish(status)
                return
        self._consume_new_rows()
        if self.proc is not None:
            rc = self.proc.poll()
            if rc is not None and self.phase not in ("done", "error"):
                status = self._read_status()
                if status.get("state") == "done":
                    self._consume_new_rows()
                    self._finish(status)
                    return
                if status.get("state") == "error":
                    self._fail(status.get("message", "erro no helper"))
                    return
                if rc == 126:
                    self._fail("autenticação cancelada ou recusada (pkexec retornou 126).")
                elif rc == 127:
                    self._fail("não há agente polkit para pedir a senha (pkexec retornou 127).")
                elif rc == 0:
                    self._finish(status or {})
                else:
                    stderr = ""
                    try:
                        stderr = (self.proc.stderr.read() if self.proc.stderr else "").strip()
                    except OSError:
                        pass
                    self._fail(stderr or f"o helper terminou com código {rc}.")
                return
        self.after(100, self._poll)

    def _finish(self, status: dict) -> None:
        if self.phase == "done":
            return
        self.phase = "done"
        self._consume_new_rows()
        self._update_counts(status)
        self.stop_button.configure(state="disabled")
        self.app.set_monitor_active(False)
        if status.get("state") == "cancelled":
            self.status_label.configure(text="Monitor cancelado.")
        else:
            self.status_label.configure(text=f"Monitor parado — log salvo em {self.capture_file}")

    def _fail(self, message: str) -> None:
        if self.phase == "error":
            return
        self.phase = "error"
        self.stop_button.configure(state="disabled")
        self.status_label.configure(text=f"Erro: {message}")
        self.app.set_monitor_active(False)
        try:
            messagebox.showerror("Erro no monitor", message, parent=self)
        except tk.TclError:
            pass

    def stop(self) -> None:
        if self.phase in ("done", "error", "stopping"):
            return
        was_waiting = self.phase == "waiting_auth"
        self.phase = "stopping"
        self.stop_button.configure(state="disabled")
        self.status_label.configure(
            text="Parando... (se houver diálogo de senha aberto, feche-o)." if was_waiting
            else "Parando...")
        self._write_stop()

    def close(self) -> None:
        if self.closed:
            return
        if self.proc is not None and self.proc.poll() is None:
            self._write_stop()
            try:
                self.proc.wait(timeout=1.5)
            except Exception:
                pass
        self.closed = True
        self.app.set_monitor_active(False)
        if self.app.monitor_window is self:
            self.app.monitor_window = None
        self.destroy()


def main() -> int:
    app = BoomerangCaptureApp()
    app.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
