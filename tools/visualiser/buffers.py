"""Накопичувачі даних (без залежностей від Qt)."""
from __future__ import annotations

import math
from typing import List, Tuple

import numpy as np

from protocol import MeasSample, SAMPLE_PERIOD_S


class ScopeBuffer:
    """Кільцевий буфер відліків осцилограми (останні ~5 хв при 500 Гц)."""

    def __init__(self, capacity: int = 150_000) -> None:
        self.cap = capacity
        self.t = np.empty(capacity)
        self.a = np.empty(capacity)
        self.b = np.empty(capacity)
        self.n = 0
        self.missed = 0          # відліки, яких бракує (за розривами в мітках часу)

    def clear(self) -> None:
        self.n = 0
        self.missed = 0

    def append_many(self, t: np.ndarray, a: np.ndarray, b: np.ndarray) -> None:
        if t.size == 0:
            return

        # Час пішов назад: контролер перезапущено або команда S подана повторно
        back = np.nonzero(np.diff(t) < 0)[0]
        if back.size:
            self.clear()
            cut = int(back[-1]) + 1
            t, a, b = t[cut:], a[cut:], b[cut:]
        elif self.n and t[0] < self.t[self.n - 1]:
            self.clear()

        prev = self.t[self.n - 1:self.n]
        gaps = np.diff(np.concatenate((prev, t)))
        mask = gaps > 1.5 * SAMPLE_PERIOD_S
        if mask.any():
            self.missed += int(np.rint(gaps[mask] / SAMPLE_PERIOD_S).sum()) - int(mask.sum())

        k = t.size
        if k >= self.cap:
            t, a, b = t[-self.cap:], a[-self.cap:], b[-self.cap:]
            k = self.cap
            self.n = 0
        elif self.n + k > self.cap:
            drop = self.n + k - self.cap
            for arr in (self.t, self.a, self.b):
                arr[:self.n - drop] = arr[drop:self.n]
            self.n -= drop

        self.t[self.n:self.n + k] = t
        self.a[self.n:self.n + k] = a
        self.b[self.n:self.n + k] = b
        self.n += k

    def window(self, seconds: float) -> Tuple[np.ndarray, np.ndarray, np.ndarray]:
        """Копії даних за останні `seconds` секунд."""
        if self.n == 0:
            empty = np.empty(0)
            return empty, empty, empty
        t = self.t[:self.n]
        i0 = int(np.searchsorted(t, t[-1] - seconds, side="left"))
        return t[i0:].copy(), self.a[i0:self.n].copy(), self.b[i0:self.n].copy()

    def all(self) -> Tuple[np.ndarray, np.ndarray, np.ndarray]:
        return self.t[:self.n].copy(), self.a[:self.n].copy(), self.b[:self.n].copy()


class MeasBuffer:
    """Результати вимірювання амплітуди/частоти (1 точка на секунду)."""

    def __init__(self, capacity: int = 200_000) -> None:
        self.cap = capacity
        self.t: List[float] = []
        self.amp: List[float] = []
        self.freq: List[float] = []      # NaN, якщо частоту не виміряно

    def clear(self) -> None:
        self.t.clear()
        self.amp.clear()
        self.freq.clear()

    def append(self, s: MeasSample) -> None:
        if self.t and s.t < self.t[-1]:
            self.clear()                 # час пішов назад: нова сесія
        self.t.append(s.t)
        self.amp.append(float(s.amplitude))
        self.freq.append(math.nan if s.freq_hz is None else float(s.freq_hz))
        if len(self.t) > self.cap:
            del self.t[0], self.amp[0], self.freq[0]

    def arrays(self) -> Tuple[np.ndarray, np.ndarray, np.ndarray]:
        return np.array(self.t), np.array(self.amp), np.array(self.freq)

    def __len__(self) -> int:
        return len(self.t)
