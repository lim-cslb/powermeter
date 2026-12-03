"""Джерела даних: реальний UART та симулятор (для перевірки без плати)."""
from __future__ import annotations

import math
import queue
import random
import sys
import threading
import time
from typing import List, Optional, Tuple

from protocol import (
    BAUD, CMD_STOP, COMMANDS, MODE_MEAS, MODE_SCOPE, parse_line,
)

try:                                   # pyserial потрібен лише для реального порту
    import serial
    from serial.tools import list_ports
except ImportError:                    # демо-режим працює і без нього
    serial = None
    list_ports = None

DEMO_PORT = "demo"

# Після команди S/F у буфері ще можуть бути рядки попереднього режиму
# (буфер передачі прошивки 128 байт = 11 мс + затримка USB-UART). Їх відкидаємо.
DISCARD_AFTER_COMMAND_S = 0.10


class SourceError(Exception):
    """Помилка відкриття порту / запису в порт."""


def list_serial_ports() -> List[Tuple[str, str]]:
    """[(device, підпис)] - USB-порти першими, на macOS без дублікатів /dev/tty.*"""
    if list_ports is None:
        return []
    ports = sorted(list_ports.comports(), key=lambda p: (p.vid is None, p.device))
    result: List[Tuple[str, str]] = []
    for p in ports:
        dev = p.device
        if sys.platform == "darwin":
            if dev.startswith("/dev/tty."):
                continue
            if "Bluetooth-Incoming-Port" in dev or "debug-console" in dev:
                continue
        desc = p.description if p.description and p.description != "n/a" else ""
        result.append((dev, f"{dev} — {desc}" if desc else dev))
    return result


class BaseSource:
    """Спільна частина: черга подій і розбір рядків."""

    def __init__(self) -> None:
        # Елементи: ScopeSample | MeasSample | ("error", текст)
        self.events: "queue.SimpleQueue" = queue.SimpleQueue()
        self.lines_ok = 0
        self.bad_lines = 0
        self.name = ""

    def open(self) -> None:
        raise NotImplementedError

    def close(self) -> None:
        raise NotImplementedError

    def start(self, mode: str) -> None:
        """Подати команду S або F (завжди новий старт, мітка часу з 0)."""
        raise NotImplementedError

    def stop(self) -> None:
        """Подати команду E."""
        raise NotImplementedError

    def _handle_line(self, mode: str, raw: bytes) -> None:
        sample = parse_line(mode, raw)
        if sample is None:
            self.bad_lines += 1
        else:
            self.lines_ok += 1
            self.events.put(sample)


class SerialSource(BaseSource):
    def __init__(self, port: str, baud: int = BAUD) -> None:
        super().__init__()
        self.port = port
        self.baud = baud
        self.name = port
        self._ser = None
        self._thread: Optional[threading.Thread] = None
        self._stop_evt = threading.Event()
        self._lock = threading.Lock()
        self._mode: Optional[str] = None
        self._discard_until = 0.0
        self._flush = False

    def open(self) -> None:
        if serial is None:
            raise SourceError("Не встановлено pyserial: pip install pyserial")
        try:
            self._ser = serial.Serial(self.port, self.baud, timeout=0.05, write_timeout=1.0)
        except (serial.SerialException, OSError, ValueError) as exc:
            raise SourceError(f"Не вдалося відкрити {self.port}: {exc}") from exc
        self._stop_evt.clear()
        self._thread = threading.Thread(target=self._reader, name="uart-reader", daemon=True)
        self._thread.start()

    def close(self) -> None:
        if self._ser is not None and self._ser.is_open and self._mode is not None:
            try:
                self._ser.write(CMD_STOP)          # не лишати плату в режимі виводу
            except (serial.SerialException, OSError):
                pass
        self._stop_evt.set()
        if self._thread is not None:
            self._thread.join(timeout=1.0)
            self._thread = None
        if self._ser is not None:
            try:
                self._ser.close()
            except (serial.SerialException, OSError):
                pass
            self._ser = None

    def _write(self, data: bytes) -> None:
        if self._ser is None:
            raise SourceError("Порт не відкрито")
        try:
            self._ser.write(data)
            self._ser.flush()
        except (serial.SerialException, OSError) as exc:
            raise SourceError(f"Помилка запису в {self.port}: {exc}") from exc

    def start(self, mode: str) -> None:
        with self._lock:
            self._mode = mode
            self._discard_until = time.monotonic() + DISCARD_AFTER_COMMAND_S
            self._flush = True
        self._write(COMMANDS[mode])

    def stop(self) -> None:
        with self._lock:
            self._mode = None
        self._write(CMD_STOP)

    def _reader(self) -> None:
        buf = bytearray()
        while not self._stop_evt.is_set():
            try:
                chunk = self._ser.read(self._ser.in_waiting or 1)
            except (serial.SerialException, OSError) as exc:
                self.events.put(("error", f"Втрачено зв'язок з {self.port}: {exc}"))
                return
            if not chunk:
                continue
            arrived = time.monotonic()
            with self._lock:
                mode = self._mode
                discard_until = self._discard_until
                flush = self._flush
                self._flush = False
            if flush:
                buf.clear()
            buf.extend(chunk)
            if len(buf) > 4096:                    # сміття без \n
                buf.clear()
            while True:
                nl = buf.find(b"\n")
                if nl < 0:
                    break
                raw = bytes(buf[:nl])
                del buf[:nl + 1]
                if mode is None or arrived < discard_until:
                    continue
                self._handle_line(mode, raw)


class DemoSource(BaseSource):
    """Імітує прошивку: ті самі текстові рядки, що й справжня плата."""

    def __init__(self) -> None:
        super().__init__()
        self.name = "Демо"
        self._thread: Optional[threading.Thread] = None
        self._stop_evt = threading.Event()
        self._lock = threading.Lock()
        self._mode: Optional[str] = None
        self._t0 = 0.0
        self._produced = 0
        self._phase = 0.0

    @staticmethod
    def _freq(t: float) -> float:
        return 9.0 + 7.0 * math.sin(2.0 * math.pi * t / 45.0)      # 2..16 Гц

    @staticmethod
    def _pp(t: float) -> float:
        return 520.0 + 300.0 * math.sin(2.0 * math.pi * t / 30.0)  # 220..820 відліків

    def open(self) -> None:
        self._stop_evt.clear()
        self._thread = threading.Thread(target=self._run, name="demo", daemon=True)
        self._thread.start()

    def close(self) -> None:
        self._stop_evt.set()
        if self._thread is not None:
            self._thread.join(timeout=1.0)
            self._thread = None

    def start(self, mode: str) -> None:
        with self._lock:
            self._mode = mode
            self._t0 = time.monotonic()
            self._produced = 0
            self._phase = 0.0

    def stop(self) -> None:
        with self._lock:
            self._mode = None

    def _run(self) -> None:
        while not self._stop_evt.is_set():
            time.sleep(0.02)
            with self._lock:
                mode, t0, produced = self._mode, self._t0, self._produced
            if mode is None:
                continue
            elapsed = time.monotonic() - t0
            if mode == MODE_SCOPE:
                target = int(elapsed * 500.0)
                for n in range(produced + 1, target + 1):
                    self._handle_line(mode, self._scope_line(n))
            else:
                target = int(elapsed)
                for n in range(produced + 1, target + 1):
                    self._handle_line(mode, self._meas_line(n))
            with self._lock:
                if self._mode == mode and self._t0 == t0:   # не було нового старту
                    self._produced = target

    def _scope_line(self, n: int) -> bytes:
        t = n * 0.002
        self._phase += 2.0 * math.pi * self._freq(t) * 0.002
        a = 512.0 + 0.5 * self._pp(t) * math.sin(self._phase) + random.gauss(0.0, 1.5)
        x = (t * 3.0) % 1.0
        b = 512.0 + 280.0 * (2.0 * abs(2.0 * x - 1.0) - 1.0) + random.gauss(0.0, 1.5)
        a_i = max(0, min(1023, int(round(a))))
        b_i = max(0, min(1023, int(round(b))))
        return f"{n * 2:08X},{a_i:03X},{b_i:03X}\r".encode("ascii")

    def _meas_line(self, n: int) -> bytes:
        t = float(n)
        amp = max(0, min(1023, int(self._pp(t) + random.gauss(0.0, 3.0))))
        f = self._freq(t)
        freq = "---" if (n == 1 or f < 3.0) else f"{int(round(f)):03X}"
        return f"{n * 1000:08X},{amp:03X},{freq}\r".encode("ascii")
