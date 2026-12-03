#!/usr/bin/env python3
"""Візуалізатор для прошивки STM8S103 (АЦП -> UART).

Режими:
  * Осцилограма (команда S)       - форма сигналу двох каналів у реальному часі;
  * Амплітуда / частота (команда F) - графіки розмаху і частоти (канал AIN3):
        зверху «вікно» (збільшений масштаб), знизу вся шкала часу з рухомою
        областю-вікном (як в огляді Logic 2 / PulseView).

Запуск:  python app.py
"""
from __future__ import annotations

import csv
import math
import queue
import sys

import numpy as np
import pyqtgraph as pg
from pyqtgraph.Qt import QtCore, QtGui, QtWidgets

from buffers import MeasBuffer, ScopeBuffer
from protocol import (
    ADC_FULL_SCALE, ADC_MAX, BAUD, MODE_MEAS, MODE_SCOPE, MeasSample, ScopeSample,
)
from sources import (
    DEMO_PORT, DemoSource, SerialSource, SourceError, list_serial_ports,
)

pg.setConfigOptions(antialias=False, background="#15171c", foreground="#c9cdd6")

COLOR_A = "#f5c542"
COLOR_B = "#4fc3f7"
COLOR_AMP = "#ff8a65"
COLOR_FREQ = "#81c784"
RANGE_EPS = 1e-6
DEFAULT_REFRESH_MS = 500


def style_plot(plot: pg.PlotItem, xlabel: str, ylabel: str, yunits: str | None = None,
               xunits: str | None = "с") -> None:
    plot.showGrid(x=True, y=True, alpha=0.25)
    plot.setLabel("bottom", xlabel, units=xunits)
    plot.setLabel("left", ylabel, units=yunits)
    for axis in ("bottom", "left"):
        plot.getAxis(axis).enableAutoSIPrefix(False)


class PortCombo(QtWidgets.QComboBox):
    """Список портів, який оновлюється при кожному відкритті."""

    def __init__(self) -> None:
        super().__init__()
        self.on_popup = None

    def showPopup(self) -> None:  # noqa: N802 (Qt API)
        if self.on_popup is not None:
            self.on_popup()
        super().showPopup()


# --------------------------------------------------------------------------- #
#  Сторінка осцилограми
# --------------------------------------------------------------------------- #
class ScopePage(QtWidgets.QWidget):
    WINDOWS = [("0.1 с", 0.1), ("0.2 с", 0.2), ("0.5 с", 0.5), ("1 с", 1.0), ("2 с", 2.0),
               ("5 с", 5.0), ("10 с", 10.0), ("30 с", 30.0), ("60 с", 60.0)]

    def __init__(self) -> None:
        super().__init__()
        self._ymax = float(ADC_MAX)

        root = QtWidgets.QVBoxLayout(self)
        root.setContentsMargins(0, 4, 0, 0)

        bar = QtWidgets.QHBoxLayout()
        self.win_combo = QtWidgets.QComboBox()
        for label, seconds in self.WINDOWS:
            self.win_combo.addItem(label, seconds)
        self.win_combo.setCurrentIndex(4)                       # 2 с
        self.cb_a = QtWidgets.QCheckBox("A: AIN3 / PD2")
        self.cb_a.setChecked(True)
        self.cb_b = QtWidgets.QCheckBox("B: AIN4 / PD3")
        self.cb_b.setChecked(True)
        self.cb_auto = QtWidgets.QCheckBox("Автомасштаб Y")
        self.cb_freeze = QtWidgets.QCheckBox("Заморозити екран")
        bar.addWidget(QtWidgets.QLabel("Вікно часу:"))
        bar.addWidget(self.win_combo)
        bar.addSpacing(12)
        bar.addWidget(self.cb_a)
        bar.addWidget(self.cb_b)
        bar.addSpacing(12)
        bar.addWidget(self.cb_auto)
        bar.addWidget(self.cb_freeze)
        bar.addStretch(1)
        root.addLayout(bar)

        self.plot_widget = pg.PlotWidget()
        self.plot = self.plot_widget.getPlotItem()
        style_plot(self.plot, "Час", "Значення", "відліки")
        self.plot.addLegend(offset=(10, 10))
        self.curve_a = self.plot.plot(pen=pg.mkPen(COLOR_A, width=1), name="A (AIN3)")
        self.curve_b = self.plot.plot(pen=pg.mkPen(COLOR_B, width=1), name="B (AIN4)")
        self.plot.setClipToView(True)
        self.plot.setDownsampling(auto=True, mode="peak")
        self.plot.setAutoVisible(y=True)
        self.plot.setMouseEnabled(x=False, y=True)              # вісь X керується вікном часу
        root.addWidget(self.plot_widget, 1)

        self.info = QtWidgets.QLabel(" ")
        root.addWidget(self.info)

        self.cb_a.toggled.connect(self.curve_a.setVisible)
        self.cb_b.toggled.connect(self.curve_b.setVisible)
        self.cb_auto.toggled.connect(lambda _on: self.apply_y())

    def window_seconds(self) -> float:
        return float(self.win_combo.currentData())

    def set_units(self, ylabel: str, units: str, ymax: float) -> None:
        self.plot.setLabel("left", ylabel, units=units)
        self._ymax = ymax
        self.apply_y()

    def apply_y(self) -> None:
        if self.cb_auto.isChecked():
            self.plot.enableAutoRange(axis="y", enable=True)
        else:
            self.plot.disableAutoRange(axis="y")
            self.plot.setYRange(0.0, self._ymax, padding=0.03)

    def reset(self) -> None:
        self.curve_a.setData([], [])
        self.curve_b.setData([], [])
        self.info.setText(" ")

    def update_data(self, t: np.ndarray, a: np.ndarray, b: np.ndarray) -> None:
        if t.size == 0:
            return
        width = self.window_seconds()
        hi = max(float(t[-1]), width)
        self.curve_a.setData(t, a, connect="finite")
        self.curve_b.setData(t, b, connect="finite")
        self.plot.setXRange(hi - width, hi, padding=0.0)


# --------------------------------------------------------------------------- #
#  Сторінка амплітуди / частоти
# --------------------------------------------------------------------------- #
class MeasPage(QtWidgets.QWidget):
    def __init__(self) -> None:
        super().__init__()
        self._rng = (0.0, 30.0)         # поточне вікно [lo, hi] в секундах
        self._applying = False
        self._t_end = 0.0

        root = QtWidgets.QVBoxLayout(self)
        root.setContentsMargins(0, 4, 0, 0)

        bar = QtWidgets.QHBoxLayout()
        self.win_spin = QtWidgets.QSpinBox()
        self.win_spin.setRange(2, 3600)
        self.win_spin.setValue(30)
        self.win_spin.setSuffix(" с")
        self.follow_cb = QtWidgets.QCheckBox("Слідувати за новими даними")
        self.follow_cb.setChecked(True)
        hint = QtWidgets.QLabel("Тягніть виділену область на нижніх графіках або "
                                "масштабуйте верхні колесом миші.")
        hint.setStyleSheet("color: #8a8f99;")
        bar.addWidget(QtWidgets.QLabel("Ширина вікна:"))
        bar.addWidget(self.win_spin)
        bar.addSpacing(12)
        bar.addWidget(self.follow_cb)
        bar.addSpacing(12)
        bar.addWidget(hint)
        bar.addStretch(1)
        root.addLayout(bar)

        self.glw = pg.GraphicsLayoutWidget()
        self.p_amp_d = self.glw.addPlot(row=0, col=0, title="Амплітуда — вікно")
        self.p_freq_d = self.glw.addPlot(row=0, col=1, title="Частота — вікно")
        self.p_amp_f = self.glw.addPlot(row=1, col=0, title="Амплітуда — вся шкала часу")
        self.p_freq_f = self.glw.addPlot(row=1, col=1, title="Частота — вся шкала часу")
        self.glw.ci.layout.setRowStretchFactor(0, 3)
        self.glw.ci.layout.setRowStretchFactor(1, 2)
        root.addWidget(self.glw, 1)

        style_plot(self.p_amp_d, "Час", "Амплітуда (розмах)", "відліки")
        style_plot(self.p_amp_f, "Час", "Амплітуда (розмах)", "відліки")
        style_plot(self.p_freq_d, "Час", "Частота", "Гц")
        style_plot(self.p_freq_f, "Час", "Частота", "Гц")

        for p in (self.p_amp_d, self.p_freq_d):                 # деталізація: масштаб по X
            p.setMouseEnabled(x=True, y=False)
            p.enableAutoRange(axis="y", enable=True)
            p.setAutoVisible(y=True)
        for p in (self.p_amp_f, self.p_freq_f):                 # огляд: лише область-вікно
            p.setMouseEnabled(x=False, y=False)
            p.setMenuEnabled(False)
            p.hideButtons()
            p.enableAutoRange(axis="y", enable=True)
        self.p_freq_d.setXLink(self.p_amp_d)
        self.p_freq_f.setXLink(self.p_amp_f)

        def detail_curve(plot: pg.PlotItem, color: str) -> pg.PlotDataItem:
            return plot.plot(pen=pg.mkPen(color, width=2), symbol="o", symbolSize=5,
                             symbolBrush=color, symbolPen=pg.mkPen(None))

        self.c_amp_d = detail_curve(self.p_amp_d, COLOR_AMP)
        self.c_freq_d = detail_curve(self.p_freq_d, COLOR_FREQ)
        self.c_amp_f = self.p_amp_f.plot(pen=pg.mkPen(COLOR_AMP, width=1))
        self.c_freq_f = self.p_freq_f.plot(pen=pg.mkPen(COLOR_FREQ, width=1))

        brush = pg.mkBrush(90, 140, 255, 45)
        self.region_amp = pg.LinearRegionItem(values=self._rng, brush=brush)
        self.region_freq = pg.LinearRegionItem(values=self._rng, brush=brush)
        self.p_amp_f.addItem(self.region_amp)
        self.p_freq_f.addItem(self.region_freq)

        self.info = QtWidgets.QLabel(" ")
        root.addWidget(self.info)

        # Зміни, зроблені користувачем (мишею), синхронізують усі чотири графіки
        self.p_amp_d.getViewBox().sigXRangeChanged.connect(
            lambda _vb, rng: self._on_user_range(rng[0], rng[1], from_detail=True))
        for region in (self.region_amp, self.region_freq):
            region.sigRegionChanged.connect(
                lambda r: self._on_user_range(r.getRegion()[0], r.getRegion()[1], from_detail=False))
        self.win_spin.valueChanged.connect(self._on_width_changed)
        self.follow_cb.toggled.connect(self._on_follow_toggled)

        self._set_range(*self._rng)
        self._apply_overview()

    # -- налаштування ---------------------------------------------------- #
    def set_amp_axis(self, ylabel: str, units: str) -> None:
        for p in (self.p_amp_d, self.p_amp_f):
            p.setLabel("left", ylabel, units=units)

    def reset(self) -> None:
        for curve in (self.c_amp_d, self.c_freq_d, self.c_amp_f, self.c_freq_f):
            curve.setData([], [])
        self._t_end = 0.0
        self.info.setText(" ")
        width = float(self.win_spin.value())
        self._set_range(0.0, width)
        self._apply_overview()

    # -- діапазон часу --------------------------------------------------- #
    def _set_range(self, lo: float, hi: float, update_detail: bool = True) -> None:
        self._rng = (lo, hi)
        self._applying = True
        try:
            if update_detail:
                self.p_amp_d.setXRange(lo, hi, padding=0.0)
            self.region_amp.setRegion((lo, hi))
            self.region_freq.setRegion((lo, hi))
        finally:
            self._applying = False

    def _on_user_range(self, lo: float, hi: float, from_detail: bool) -> None:
        if self._applying:
            return
        if abs(lo - self._rng[0]) < RANGE_EPS and abs(hi - self._rng[1]) < RANGE_EPS:
            return                                       # наслідок нашого власного setXRange
        if hi - lo < 1e-3:
            return
        self.follow_cb.setChecked(False)                 # користувач взяв керування на себе
        self.win_spin.blockSignals(True)
        self.win_spin.setValue(int(round(hi - lo)))
        self.win_spin.blockSignals(False)
        self._set_range(lo, hi, update_detail=not from_detail)

    def _apply_overview(self) -> None:
        width = float(self.win_spin.value())
        self.p_amp_f.setXRange(0.0, max(self._t_end, width), padding=0.01)

    def _apply_follow(self) -> None:
        width = float(self.win_spin.value())
        hi = max(self._t_end + 0.02 * width, width)
        self._set_range(hi - width, hi)

    def _on_width_changed(self, _value: int) -> None:
        width = float(self.win_spin.value())
        if self.follow_cb.isChecked():
            self._apply_follow()
        else:
            self._set_range(self._rng[0], self._rng[0] + width)
        self._apply_overview()

    def _on_follow_toggled(self, on: bool) -> None:
        if on:
            self._apply_follow()

    # -- дані ------------------------------------------------------------ #
    def update_data(self, t: np.ndarray, amp: np.ndarray, freq: np.ndarray) -> None:
        if t.size == 0:
            return
        self.c_amp_d.setData(t, amp)
        self.c_amp_f.setData(t, amp)
        self.c_freq_d.setData(t, freq, connect="finite")
        self.c_freq_f.setData(t, freq, connect="finite")
        self._t_end = float(t[-1])
        self._apply_overview()
        if self.follow_cb.isChecked():
            self._apply_follow()


# --------------------------------------------------------------------------- #
#  Головне вікно
# --------------------------------------------------------------------------- #
class MainWindow(QtWidgets.QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("STM8 ADC / UART — візуалізатор")
        self.resize(1280, 840)

        self.source = None
        self.running = False
        self.run_mode = MODE_SCOPE
        self.scope = ScopeBuffer()
        self.meas = MeasBuffer()
        self._dirty = False

        self._build_ui()
        self._refresh_ports()
        self._apply_units()
        self._update_buttons()
        self._update_status()

        self.timer = QtCore.QTimer(self)
        self.timer.timeout.connect(self._tick)
        self.timer.start(DEFAULT_REFRESH_MS)

    # -- інтерфейс ------------------------------------------------------- #
    def _build_ui(self) -> None:
        central = QtWidgets.QWidget()
        self.setCentralWidget(central)
        root = QtWidgets.QVBoxLayout(central)

        row1 = QtWidgets.QHBoxLayout()
        self.port_combo = PortCombo()
        self.port_combo.setMinimumWidth(360)
        self.port_combo.on_popup = self._refresh_ports
        self.btn_refresh = QtWidgets.QPushButton("Оновити")
        self.btn_connect = QtWidgets.QPushButton("Підключити")
        row1.addWidget(QtWidgets.QLabel("UART порт:"))
        row1.addWidget(self.port_combo)
        row1.addWidget(self.btn_refresh)
        row1.addWidget(self.btn_connect)
        row1.addStretch(1)
        root.addLayout(row1)

        row2 = QtWidgets.QHBoxLayout()
        self.mode_combo = QtWidgets.QComboBox()
        self.mode_combo.addItem("Осцилограма (команда S)", MODE_SCOPE)
        self.mode_combo.addItem("Амплітуда / частота (команда F)", MODE_MEAS)
        self.btn_start = QtWidgets.QPushButton("Старт")
        self.btn_stop = QtWidgets.QPushButton("Стоп (E)")
        self.unit_combo = QtWidgets.QComboBox()
        self.unit_combo.addItem("Відліки АЦП", "counts")
        self.unit_combo.addItem("Вольти", "volts")
        self.vref_spin = QtWidgets.QDoubleSpinBox()
        self.vref_spin.setRange(1.0, 6.0)
        self.vref_spin.setDecimals(2)
        self.vref_spin.setSingleStep(0.1)
        self.vref_spin.setValue(3.3)
        self.vref_spin.setPrefix("Vref ")
        self.vref_spin.setSuffix(" В")
        self.refresh_spin = QtWidgets.QSpinBox()
        self.refresh_spin.setRange(100, 5000)
        self.refresh_spin.setSingleStep(100)
        self.refresh_spin.setValue(DEFAULT_REFRESH_MS)
        self.refresh_spin.setSuffix(" мс")
        row2.addWidget(QtWidgets.QLabel("Режим:"))
        row2.addWidget(self.mode_combo)
        row2.addWidget(self.btn_start)
        row2.addWidget(self.btn_stop)
        row2.addSpacing(20)
        row2.addWidget(QtWidgets.QLabel("Одиниці:"))
        row2.addWidget(self.unit_combo)
        row2.addWidget(self.vref_spin)
        row2.addSpacing(20)
        row2.addWidget(QtWidgets.QLabel("Оновлення:"))
        row2.addWidget(self.refresh_spin)
        row2.addStretch(1)
        root.addLayout(row2)

        self.scope_page = ScopePage()
        self.meas_page = MeasPage()
        self.stack = QtWidgets.QStackedWidget()
        self.stack.addWidget(self.scope_page)
        self.stack.addWidget(self.meas_page)
        root.addWidget(self.stack, 1)

        self.status_label = QtWidgets.QLabel()
        self.statusBar().addWidget(self.status_label, 1)

        menu = self.menuBar().addMenu("Файл")
        act_save = QtGui.QAction("Зберегти дані в CSV…", self)
        act_save.setShortcut(QtGui.QKeySequence("Ctrl+S"))
        act_save.triggered.connect(self._export_csv)
        act_quit = QtGui.QAction("Вийти", self)
        act_quit.setShortcut(QtGui.QKeySequence("Ctrl+Q"))
        act_quit.triggered.connect(self.close)
        menu.addAction(act_save)
        menu.addSeparator()
        menu.addAction(act_quit)

        self.btn_refresh.clicked.connect(self._refresh_ports)
        self.btn_connect.clicked.connect(self._toggle_connection)
        self.btn_start.clicked.connect(self._start)
        self.btn_stop.clicked.connect(self._stop)
        self.mode_combo.currentIndexChanged.connect(self._on_mode_changed)
        self.unit_combo.currentIndexChanged.connect(self._apply_units)
        self.vref_spin.valueChanged.connect(self._apply_units)
        self.refresh_spin.valueChanged.connect(lambda ms: self.timer.setInterval(ms))
        self.scope_page.win_combo.currentIndexChanged.connect(self._refresh_view)
        self.scope_page.cb_freeze.toggled.connect(lambda on: None if on else self._refresh_view())

    # -- порти ----------------------------------------------------------- #
    def _refresh_ports(self) -> None:
        current = self.port_combo.currentData()
        self.port_combo.blockSignals(True)
        self.port_combo.clear()
        for device, label in list_serial_ports():
            self.port_combo.addItem(label, device)
        self.port_combo.addItem("Демо (симулятор, без плати)", DEMO_PORT)
        idx = self.port_combo.findData(current) if current is not None else -1
        self.port_combo.setCurrentIndex(idx if idx >= 0 else 0)
        self.port_combo.blockSignals(False)

    def _toggle_connection(self) -> None:
        if self.source is None:
            self._connect()
        else:
            self._disconnect()

    def _connect(self) -> bool:
        device = self.port_combo.currentData()
        source = DemoSource() if device == DEMO_PORT else SerialSource(device, BAUD)
        try:
            source.open()
        except SourceError as exc:
            QtWidgets.QMessageBox.critical(self, "Помилка підключення", str(exc))
            self._refresh_ports()
            return False
        self.source = source
        self._update_buttons()
        self._update_status()
        return True

    def _disconnect(self) -> None:
        source, self.source = self.source, None
        self.running = False
        if source is not None:
            source.close()
        self._update_buttons()
        self._update_status()

    # -- керування режимами ---------------------------------------------- #
    def _clear_data(self, mode: str) -> None:
        if mode == MODE_SCOPE:
            self.scope.clear()
            self.scope_page.reset()
        else:
            self.meas.clear()
            self.meas_page.reset()

    def _start(self) -> None:
        """S / F: завжди новий старт - прошивка обнуляє мітку часу, ми чистимо дані."""
        if self.source is None and not self._connect():
            return
        mode = self.mode_combo.currentData()
        self._clear_data(mode)
        try:
            self.source.start(mode)
        except SourceError as exc:
            self._fail(str(exc))
            return
        self.run_mode = mode
        self.running = True
        self._update_buttons()
        self._update_status()

    def _stop(self) -> None:
        if self.source is not None:
            try:
                self.source.stop()
            except SourceError as exc:
                self._fail(str(exc))
                return
        self.running = False
        self._update_buttons()
        self._update_status()

    def _fail(self, message: str) -> None:
        self._disconnect()
        QtWidgets.QMessageBox.warning(self, "Помилка порту", message)

    def _on_mode_changed(self) -> None:
        mode = self.mode_combo.currentData()
        self.stack.setCurrentIndex(0 if mode == MODE_SCOPE else 1)
        if self.running:
            self._start()                       # перемикання «на льоту» = нова команда
        else:
            self._refresh_view()
        self._update_status()

    # -- одиниці --------------------------------------------------------- #
    def _scale(self) -> tuple[float, str]:
        if self.unit_combo.currentData() == "volts":
            return self.vref_spin.value() / ADC_FULL_SCALE, "В"
        return 1.0, "відліки"

    def _apply_units(self) -> None:
        scale, unit = self._scale()
        name = "Напруга" if unit == "В" else "Значення АЦП"
        self.scope_page.set_units(name, unit, ADC_MAX * scale)
        self.meas_page.set_amp_axis("Амплітуда (розмах)", unit)
        self.vref_spin.setEnabled(unit == "В")
        self._refresh_view()

    # -- цикл оновлення (кожні 0.5 с) ------------------------------------ #
    def _tick(self) -> None:
        self._drain()
        if not self._dirty:
            return
        if self.stack.currentIndex() == 0 and self.scope_page.cb_freeze.isChecked():
            return
        self._dirty = False
        self._refresh_view()
        self._update_status()

    def _drain(self) -> None:
        if self.source is None:
            return
        scope_t, scope_a, scope_b = [], [], []
        error = None
        while True:
            try:
                ev = self.source.events.get_nowait()
            except queue.Empty:
                break
            if isinstance(ev, ScopeSample):
                if self.running and self.run_mode == MODE_SCOPE:
                    scope_t.append(ev.t)
                    scope_a.append(ev.a)
                    scope_b.append(ev.b)
            elif isinstance(ev, MeasSample):
                if self.running and self.run_mode == MODE_MEAS:
                    self.meas.append(ev)
                    self._dirty = True
            elif isinstance(ev, tuple) and ev and ev[0] == "error":
                error = str(ev[1])
        if scope_t:
            self.scope.append_many(np.array(scope_t), np.array(scope_a), np.array(scope_b))
            self._dirty = True
        if error is not None:
            self._fail(error)

    def _refresh_view(self) -> None:
        scale, unit = self._scale()
        if self.mode_combo.currentData() == MODE_SCOPE:
            t, a, b = self.scope.window(self.scope_page.window_seconds())
            self.scope_page.update_data(t, a * scale, b * scale)
            self.scope_page.info.setText(self._scope_info(scale, unit))
        else:
            t, amp, freq = self.meas.arrays()
            self.meas_page.update_data(t, amp * scale, freq)
            self.meas_page.info.setText(self._meas_info(scale, unit))

    @staticmethod
    def _fmt_value(counts: float, scale: float, unit: str) -> str:
        if math.isnan(counts):
            return "—"
        if unit == "В":
            return f"{counts * scale:.3f} В ({int(counts)})"
        return f"{int(counts)}"

    def _scope_info(self, scale: float, unit: str) -> str:
        n = self.scope.n
        if n == 0:
            return "Немає даних"
        a = self._fmt_value(float(self.scope.a[n - 1]), scale, unit)
        b = self._fmt_value(float(self.scope.b[n - 1]), scale, unit)
        tt, _, _ = self.scope.window(1.0)
        rate = (tt.size - 1) / (tt[-1] - tt[0]) if tt.size > 1 else 0.0
        return (f"A: {a}   |   B: {b}   |   частота вибірки ≈ {rate:.0f} Гц   |   "
                f"пропущено відліків: {self.scope.missed}   |   t = {self.scope.t[n - 1]:.3f} с")

    def _meas_info(self, scale: float, unit: str) -> str:
        if len(self.meas) == 0:
            return "Немає даних (перший результат з'явиться через ~1 с, частота — через ~2 с)"
        amp = self._fmt_value(self.meas.amp[-1], scale, unit)
        f = self.meas.freq[-1]
        freq = "не виміряно" if math.isnan(f) else f"{int(f)} Гц"
        return (f"Амплітуда: {amp}   |   частота: {freq}   |   точок: {len(self.meas)}   |   "
                f"t = {self.meas.t[-1]:.0f} с")

    # -- стан ------------------------------------------------------------ #
    def _update_buttons(self) -> None:
        connected = self.source is not None
        self.btn_connect.setText("Відключити" if connected else "Підключити")
        self.port_combo.setEnabled(not connected)
        self.btn_refresh.setEnabled(not connected)
        self.btn_stop.setEnabled(self.running)
        self.btn_start.setText("Перезапуск" if self.running else "Старт")

    def _update_status(self) -> None:
        if self.source is None:
            self.status_label.setText("Не підключено")
            return
        state = "зупинено"
        if self.running:
            state = "осцилограма (S)" if self.run_mode == MODE_SCOPE else "амплітуда/частота (F)"
        self.status_label.setText(
            f"{self.source.name} @ {BAUD}   |   {state}   |   "
            f"рядків: {self.source.lines_ok}   |   помилок розбору: {self.source.bad_lines}")

    # -- експорт --------------------------------------------------------- #
    def _export_csv(self) -> None:
        scope_mode = self.mode_combo.currentData() == MODE_SCOPE
        default = "oscilloscope.csv" if scope_mode else "amplitude_frequency.csv"
        path, _ = QtWidgets.QFileDialog.getSaveFileName(self, "Зберегти CSV", default,
                                                        "CSV (*.csv)")
        if not path:
            return
        with open(path, "w", newline="", encoding="utf-8") as fh:
            writer = csv.writer(fh)
            if scope_mode:
                t, a, b = self.scope.all()
                writer.writerow(["t_s", "A_AIN3_counts", "B_AIN4_counts"])
                for row in zip(t, a, b):
                    writer.writerow([f"{row[0]:.3f}"] + ["" if math.isnan(v) else int(v)
                                                         for v in row[1:]])
            else:
                t, amp, freq = self.meas.arrays()
                writer.writerow(["t_s", "amplitude_counts", "frequency_hz"])
                for ts, am, fr in zip(t, amp, freq):
                    writer.writerow([f"{ts:.3f}", int(am), "" if math.isnan(fr) else int(fr)])
        self.statusBar().showMessage(f"Збережено: {path}", 5000)

    def closeEvent(self, event) -> None:  # noqa: N802 (Qt API)
        self.timer.stop()
        self._disconnect()
        event.accept()


def main() -> None:
    app = pg.mkQApp("STM8 ADC visualizer")
    window = MainWindow()
    window.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
