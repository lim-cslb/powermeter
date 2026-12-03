"""Протокол прошивки STM8S103 (UART 115200 8N1).

Команди (1 байт):  S - осцилограма,  F - амплітуда/частота,  E - стоп.

Рядки у відповідь (HEX, завершуються \\r\\n):
    режим S:  TTTTTTTT,AAA,BBB   мітка часу (мс), АЦП AIN3 (PD2), АЦП AIN4 (PD3)
    режим F:  TTTTTTTT,AAA,FFF   мітка часу (мс), розмах (відліки), частота (Гц) або ---
АЦП: 10 біт (0..3FF), значення FFF = таймаут перетворення.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass
from typing import Optional, Union

BAUD = 115200

MODE_SCOPE = "scope"
MODE_MEAS = "meas"

CMD_STOP = b"E"
COMMANDS = {MODE_SCOPE: b"S", MODE_MEAS: b"F"}

ADC_MAX = 1023            # 10-bit ADC
ADC_FULL_SCALE = 1024.0   # 1 LSB = Vref / 1024
ADC_ERROR = 0xFFF         # firmware marker: conversion timeout
SAMPLE_PERIOD_S = 0.002   # SAMPLE_PERIOD_MS in firmware (500 Hz)

_SCOPE_RE = re.compile(r"^([0-9A-Fa-f]{8}),([0-9A-Fa-f]{3}),([0-9A-Fa-f]{3})$")
_MEAS_RE = re.compile(r"^([0-9A-Fa-f]{8}),([0-9A-Fa-f]{3}),([0-9A-Fa-f]{3}|---)$")


@dataclass(frozen=True)
class ScopeSample:
    t: float       # seconds since start (device clock)
    a: float       # AIN3 counts, NaN on ADC timeout
    b: float       # AIN4 counts, NaN on ADC timeout


@dataclass(frozen=True)
class MeasSample:
    t: float                 # seconds since start (device clock)
    amplitude: int           # peak-to-peak, ADC counts
    freq_hz: Optional[int]   # None if the firmware could not measure it


Sample = Union[ScopeSample, MeasSample]


def _adc_value(text: str) -> Optional[float]:
    """float - OK, NaN - ADC timeout, None - invalid value (corrupted line)."""
    value = int(text, 16)
    if value == ADC_ERROR:
        return math.nan
    if value > ADC_MAX:
        return None
    return float(value)


def parse_scope_line(text: str) -> Optional[ScopeSample]:
    m = _SCOPE_RE.match(text)
    if m is None:
        return None
    a = _adc_value(m.group(2))
    b = _adc_value(m.group(3))
    if a is None or b is None:
        return None
    return ScopeSample(int(m.group(1), 16) / 1000.0, a, b)


def parse_meas_line(text: str) -> Optional[MeasSample]:
    m = _MEAS_RE.match(text)
    if m is None:
        return None
    amplitude = int(m.group(2), 16)
    if amplitude > ADC_MAX:
        return None
    freq_text = m.group(3)
    freq = None if freq_text == "---" else int(freq_text, 16)
    return MeasSample(int(m.group(1), 16) / 1000.0, amplitude, freq)


def parse_line(mode: str, raw: bytes) -> Optional[Sample]:
    """Parse one received line according to the current mode. None = bad line."""
    text = raw.decode("ascii", errors="ignore").strip()
    if mode == MODE_SCOPE:
        return parse_scope_line(text)
    if mode == MODE_MEAS:
        return parse_meas_line(text)
    return None
