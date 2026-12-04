"""Unit tests for pure logic in daq_xy_qt_readback."""

from __future__ import annotations

import os
import math
import unittest
import pathlib
import sys
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "src"))

from PySide6.QtCore import QPoint, QRect, QSize, Qt
from PySide6.QtGui import QCloseEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

import daq_xy_qt_readback.daq_xy_qt_readback as ui_mod
from daq_xy_qt_readback.coordinate_transform import MappingSettings
from daq_xy_qt_readback.daq_xy_qt_readback import _clamp, _next_ramp_point


class _FakeTask:
    def __init__(self) -> None:
        self.closed = False

    def close(self) -> None:
        self.closed = True


class FakeDaqControl:
    initial_outputs = {"ao0": 0.0, "ao1": 0.0}
    fail_readback = False

    def __init__(self, device_name: str) -> None:
        self.device_name = device_name
        self.ai_task = _FakeTask()
        self.ao_task = _FakeTask()
        self.ai_index = 0
        self.ao_index = 0
        self.x_indexes: dict[str, int] = {}
        self.y_indexes: dict[str, int] = {}
        self.x_values: list[float] = []
        self.y_values: list[float] = []
        self._ordered_addresses: list[str] = []
        self.hardware = {k: float(v) for k, v in type(self).initial_outputs.items()}
        self.fail_readback = bool(type(self).fail_readback)
        self.write_calls: list[tuple[float, ...]] = []

    def add_ao_channel(self, address: str, variable: str) -> None:
        measured = float(self.hardware[address])
        self.x_indexes[variable] = self.ao_index
        self.y_indexes["measured_" + variable] = self.ai_index
        self.x_values.append(measured)
        self.y_values.append(measured)
        self._ordered_addresses.append(address)
        self.ai_index += 1
        self.ao_index += 1

    def receive_x(self, variable: str, value: float) -> None:
        self.x_values[self.x_indexes[variable]] = float(value)

    def write_x(self) -> None:
        self.write_calls.append(tuple(float(v) for v in self.x_values))
        for address, value in zip(self._ordered_addresses, self.x_values):
            self.hardware[address] = float(value)
        self.read_y()

    def read_y(self) -> None:
        if self.fail_readback:
            raise RuntimeError("AO readback unavailable")
        self.y_values = [float(self.hardware[address]) for address in self._ordered_addresses]

    def send_y(self, variable: str) -> float:
        if self.fail_readback:
            raise RuntimeError("AO readback unavailable")
        return float(self.y_values[self.y_indexes[variable]])


class _CommandOnlyDaq(FakeDaqControl):
    """Match the real backend: writing does not also perform an AI read."""

    def write_x(self) -> None:
        self.write_calls.append(tuple(float(v) for v in self.x_values))
        for address, value in zip(self._ordered_addresses, self.x_values):
            self.hardware[address] = float(value)


class _OffsetReadbackDaq(_CommandOnlyDaq):
    def read_y(self) -> None:
        super().read_y()
        self.y_values = [value + 0.001 for value in self.y_values]


class ClampTests(unittest.TestCase):
    def test_clamp_bounds(self) -> None:
        self.assertEqual(_clamp(-1.0), 0.0)
        self.assertEqual(_clamp(11.0), 10.0)
        self.assertEqual(_clamp(5.5), 5.5)


class RampMathTests(unittest.TestCase):
    def test_next_point_lands_on_target_when_close(self) -> None:
        x, y = _next_ramp_point(1.0, 1.0, 1.02, 1.01, 0.05)
        self.assertAlmostEqual(x, 1.02)
        self.assertAlmostEqual(y, 1.01)

    def test_next_point_moves_exact_step_toward_target(self) -> None:
        x, y = _next_ramp_point(0.0, 0.0, 1.0, 0.0, 0.2)
        self.assertAlmostEqual(x, 0.2)
        self.assertAlmostEqual(y, 0.0)


class WindowGeometryTests(unittest.TestCase):
    def test_centered_top_left_uses_available_screen_geometry(self) -> None:
        available = QRect(0, 40, 1920, 1040)

        position = ui_mod._centered_top_left(available, QSize(190, 190))

        self.assertEqual(position, QPoint(865, 465))

    def test_centered_top_left_supports_negative_monitor_coordinates(self) -> None:
        available = QRect(-1920, -120, 1920, 1080)

        position = ui_mod._centered_top_left(available, QSize(1180, 720))

        self.assertEqual(position, QPoint(-1550, 60))


class DaqInterfaceSafetyTests(unittest.TestCase):
    def setUp(self) -> None:
        FakeDaqControl.initial_outputs = {"ao0": 0.0, "ao1": 0.0}
        FakeDaqControl.fail_readback = False
        self._patcher = mock.patch.object(ui_mod, "_RealDaqControl", FakeDaqControl)
        self._patcher.start()

    def tearDown(self) -> None:
        self._patcher.stop()

    def test_init_preserves_existing_outputs_without_write(self) -> None:
        FakeDaqControl.initial_outputs = {"ao0": 3.25, "ao1": 6.5}

        daq = ui_mod.DaqInterface("Dev1", "ao0", "ao1")

        self.assertAlmostEqual(daq._vx, 3.25)
        self.assertAlmostEqual(daq._vy, 6.5)
        self.assertFalse(daq.readback_uncertain)
        self.assertEqual(daq._daq.write_calls, [])

    def test_init_uses_preserved_driver_cache_if_readback_is_unavailable(self) -> None:
        FakeDaqControl.initial_outputs = {"ao0": 1.5, "ao1": 8.75}
        FakeDaqControl.fail_readback = True

        daq = ui_mod.DaqInterface("Dev1", "ao0", "ao1")

        self.assertAlmostEqual(daq._vx, 1.5)
        self.assertAlmostEqual(daq._vy, 8.75)
        self.assertTrue(daq.readback_uncertain)
        self.assertIn("No startup write was issued", daq.readback_status)
        self.assertEqual(daq._daq.write_calls, [])

    def test_close_does_not_write_outputs(self) -> None:
        FakeDaqControl.initial_outputs = {"ao0": 2.0, "ao1": 4.0}

        daq = ui_mod.DaqInterface("Dev1", "ao0", "ao1")
        daq.close()

        self.assertEqual(daq._daq.write_calls, [])
        self.assertTrue(daq._daq.ao_task.closed)
        self.assertTrue(daq._daq.ai_task.closed)

    def test_explicit_write_is_the_only_operation_that_changes_outputs(self) -> None:
        FakeDaqControl.initial_outputs = {"ao0": 2.0, "ao1": 4.0}

        daq = ui_mod.DaqInterface("Dev1", "ao0", "ao1")
        daq.write_outputs(2.5, 4.5)

        self.assertEqual(daq._daq.write_calls, [(2.5, 4.5)])
        self.assertAlmostEqual(daq._daq.hardware["ao0"], 2.5)
        self.assertAlmostEqual(daq._daq.hardware["ao1"], 4.5)

    def test_finite_out_of_range_readback_is_preserved_including_cache(self) -> None:
        FakeDaqControl.initial_outputs = {"ao0": -2.0, "ao1": 12.0}
        daq = ui_mod.DaqInterface("Dev1", "ao0", "ao1")
        try:
            self.assertEqual(daq.read_outputs(), (-2.0, 12.0))
            self.assertFalse(daq.readback_uncertain)
            daq._daq.fail_readback = True
            self.assertEqual(daq.read_outputs(), (-2.0, 12.0))
            self.assertTrue(daq.readback_uncertain)
            self.assertEqual(daq._daq.write_calls, [])
        finally:
            daq.close()

    def test_nonfinite_readback_keeps_last_finite_values_and_is_uncertain(self) -> None:
        FakeDaqControl.initial_outputs = {"ao0": 2.0, "ao1": 4.0}
        for invalid in (float("nan"), float("inf"), float("-inf")):
            with self.subTest(readback=invalid):
                daq = ui_mod.DaqInterface("Dev1", "ao0", "ao1")
                try:
                    daq._daq.hardware.update(ao0=invalid, ao1=invalid)
                    self.assertEqual(daq.read_outputs(), (2.0, 4.0))
                    self.assertTrue(daq.readback_uncertain)
                    self.assertEqual(daq._daq.write_calls, [])
                finally:
                    daq.close()


class WindowSafetyTests(unittest.TestCase):
    def setUp(self) -> None:
        FakeDaqControl.initial_outputs = {"ao0": 7.0, "ao1": 1.25}
        FakeDaqControl.fail_readback = False
        self._patcher = mock.patch.object(ui_mod, "_RealDaqControl", FakeDaqControl)
        self._patcher.start()
        self._positioner_patcher = mock.patch.object(
            ui_mod,
            "load_positioner_settings",
            return_value=ui_mod.PositionerSettings(enabled=False),
        )
        self._positioner_patcher.start()
        self.app = QApplication.instance() or QApplication([])

    def tearDown(self) -> None:
        self._positioner_patcher.stop()
        self._patcher.stop()

    def _connect_daq(self, win: ui_mod.DaqXYWindow) -> ui_mod.DaqInterface:
        win._on_daq_connect_clicked()
        self.assertTrue(win._daq_connected)
        self.assertIsInstance(win._daq, ui_mod.DaqInterface)
        return win._daq

    def test_compact_can_enable_daq_without_anc300_or_resetting_voltage(self) -> None:
        win = ui_mod.DaqXYWindow("Dev1", "ao0", "ao1", MappingSettings(), ["Dev1"], {})
        try:
            daq = self._connect_daq(win)
            win._enter_compact_mode()
            self.assertTrue(win.compact_btn_scanner_enable.isEnabled())
            win.compact_btn_scanner_enable.click()
            self.assertTrue(win._enabled)
            self.assertTrue(win.chk_enable.isChecked())
            self.assertEqual(daq._daq.write_calls, [])
            before = win._target_rx
            win.compact_btn_right.click()
            self.assertAlmostEqual(win._target_rx, before + ui_mod.STEP_PER_MOVE)
            win.compact_btn_scanner_enable.click()
            self.assertFalse(win._enabled)
            self.assertFalse(win._ramp_timer.isActive())
            self.assertFalse(win.compact_btn_right.isEnabled())
        finally:
            win.close()

    def test_positioner_failure_leaves_scanner_status_and_ramp_unchanged(self) -> None:
        win = ui_mod.DaqXYWindow("Dev1", "ao0", "ao1", MappingSettings(), ["Dev1"], {})
        try:
            daq = self._connect_daq(win)
            win.chk_enable.setChecked(True)
            win._ground_daq_outputs()
            status = win.compact_lbl_scanner_state.text()
            win._on_positioner_failed("Serial connection lost")
            self.assertEqual(win.compact_lbl_scanner_state.text(), status)
            self.assertTrue(win._ramp_timer.isActive())
            self.assertTrue(win._daq_ground_pending)
            for _ in range(200):
                win._ramp_step()
                if not win._daq_ground_pending:
                    break
            self.assertEqual(win._daq_ground_state, "GROUNDED")
            self.assertEqual(daq._daq.write_calls[-1], (0.0, 0.0))
        finally:
            win.close()

    def test_disconnected_daq_does_not_report_measured_readback(self) -> None:
        win = ui_mod.DaqXYWindow("Dev1", "ao0", "ao1", MappingSettings(), ["Dev1"], {})
        try:
            self.assertNotIn("measured", win.lbl_status.text().lower())
            self._connect_daq(win)
            self.assertIn("readback=measured", win.lbl_status.text())
            win._on_daq_disconnected()
            self.assertNotIn("measured", win.lbl_status.text().lower())
        finally:
            win.close()

    def test_daq_write_failure_is_visible_in_scanner_status(self) -> None:
        class FailingWriteDaq(FakeDaqControl):
            def write_x(self) -> None:
                raise RuntimeError("DAQ write failed")

        with mock.patch.object(ui_mod, "_RealDaqControl", FailingWriteDaq):
            win = ui_mod.DaqXYWindow("Dev1", "ao0", "ao1", MappingSettings(), ["Dev1"], {})
            try:
                self._connect_daq(win)
                win.chk_enable.setChecked(True)
                win.btn_right.click()
                with self.assertLogs(ui_mod.LOGGER, level="ERROR"):
                    win._ramp_step()
                self.assertFalse(win._enabled)
                self.assertFalse(win._ramp_timer.isActive())
                self.assertIn("fault", win.compact_lbl_scanner_state.text().lower())
                self.assertNotIn("measured", win.compact_lbl_scanner_state.text().lower())
            finally:
                win.close()

    def test_scanner_and_positioner_actions_do_not_write_to_the_other_device(self) -> None:
        from test_anc300_positioner import FakeSerial

        serial = FakeSerial()
        settings = ui_mod.PositionerSettings(enabled=True, port="COM9")
        with mock.patch.object(ui_mod, "load_positioner_settings", return_value=settings):
            win = ui_mod.DaqXYWindow("Dev1", "ao0", "ao1", MappingSettings(), ["Dev1"], {})
        # Replace only the physical serial transport; run the real threaded worker/protocol.
        win._positioner_worker._positioner = ui_mod.ANC300Positioner(serial_factory=lambda **_: serial)

        def wait_for(predicate):
            for _ in range(100):
                if predicate():
                    return
                QTest.qWait(10)
            self.fail("Positioner worker did not finish")

        try:
            daq = self._connect_daq(win)
            win.btn_positioner_connect.click()
            wait_for(lambda: win._positioner_connected and not win._positioner_busy)
            serial_before = list(serial.writes)
            win.compact_btn_scanner_enable.click()
            self.assertEqual(daq._daq.write_calls, [])
            for button in (win.btn_right, win.compact_btn_right):
                button.click()
                win._ramp_step()
            win.btn_stop_scanner_ramp.click()
            win.compact_btn_daq_ground.click()
            for _ in range(200):
                win._ramp_step()
                if not win._daq_ground_pending:
                    break
            self.assertEqual(win._daq_ground_state, "GROUNDED")
            self.assertEqual(serial.writes, serial_before)
            daq_before = list(daq._daq.write_calls)
            for button in (win.btn_positioner_ground, win.compact_btn_positioner_enable):
                button.click()
                wait_for(lambda: not win._positioner_busy)
            self.assertEqual(serial.writes[-6:], [
                "setm 4 stp", "getm 4", "setm 5 stp", "getm 5", "setm 6 stp", "getm 6",
            ])
            self.assertEqual(daq._daq.write_calls, daq_before)
            self.assertEqual((win._vx, win._vy), (0.0, 0.0))
        finally:
            win.close()

    def test_daq_starts_disconnected_with_independent_connection_control(self) -> None:
        win = ui_mod.DaqXYWindow(
            dev_name="Dev1",
            ao_x="ao0",
            ao_y="ao1",
            mapping=MappingSettings(),
            devices=["Dev1"],
            channels_by_device={"Dev1": ["ao0", "ao1"]},
            demo_reason=None,
        )
        try:
            self.assertFalse(win._daq_connected)
            self.assertIsNone(win._daq)
            self.assertEqual(win.btn_daq_connect.text(), "Connect")
            self.assertFalse(win.chk_enable.isEnabled())
        finally:
            win.close()

    def test_daq_connection_button_toggles_without_changing_anc300_connection(self) -> None:
        win = ui_mod.DaqXYWindow(
            dev_name="Dev1",
            ao_x="ao0",
            ao_y="ao1",
            mapping=MappingSettings(),
            devices=["Dev1"],
            channels_by_device={"Dev1": ["ao0", "ao1"]},
            demo_reason=None,
        )
        try:
            win._positioner_connected = True
            daq = self._connect_daq(win)

            self.assertEqual(win.btn_daq_connect.text(), "Disconnect")
            self.assertTrue(win._positioner_connected)
            win._on_daq_connect_clicked()
            self.assertEqual(win.btn_daq_connect.text(), "Connect")
            self.assertFalse(win._daq_connected)
            self.assertTrue(win._positioner_connected)
            self.assertTrue(daq._daq.ao_task.closed)
            self.assertEqual(daq._daq.write_calls, [])
        finally:
            win.close()

    def test_anc300_can_connect_while_daq_is_disconnected(self) -> None:
        win = ui_mod.DaqXYWindow(
            dev_name="Dev1",
            ao_x="ao0",
            ao_y="ao1",
            mapping=MappingSettings(),
            devices=["Dev1"],
            channels_by_device={"Dev1": ["ao0", "ao1"]},
            demo_reason=None,
        )
        try:
            win._positioner_settings = ui_mod.PositionerSettings(enabled=True, port="COM4")
            win._update_positioner_controls()

            self.assertFalse(win._daq_connected)
            self.assertTrue(win.btn_positioner_connect.isEnabled())
        finally:
            win.close()

    def test_daq_disconnect_does_not_change_anc300_connection(self) -> None:
        win = ui_mod.DaqXYWindow(
            dev_name="Dev1",
            ao_x="ao0",
            ao_y="ao1",
            mapping=MappingSettings(),
            devices=["Dev1"],
            channels_by_device={"Dev1": ["ao0", "ao1"]},
            demo_reason=None,
        )
        try:
            win._positioner_connected = True
            win._daq_connected = True
            win._on_daq_disconnected("DAQ disconnected")
            self.assertTrue(win._positioner_connected)
            self.assertFalse(win._daq_connected)
        finally:
            win.close()

    def test_anc300_disconnect_does_not_stop_daq_or_change_outputs(self) -> None:
        win = ui_mod.DaqXYWindow(
            dev_name="Dev1",
            ao_x="ao0",
            ao_y="ao1",
            mapping=MappingSettings(),
            devices=["Dev1"],
            channels_by_device={"Dev1": ["ao0", "ao1"]},
            demo_reason=None,
        )
        try:
            win._daq_connected = True
            win._positioner_connected = True
            win._enabled = True
            win._target_vx, win._target_vy = 3.0, 4.0
            win._on_positioner_disconnected("ANC300 disconnected")
            self.assertTrue(win._daq_connected)
            self.assertTrue(win._enabled)
            self.assertEqual((win._target_vx, win._target_vy), (3.0, 4.0))
        finally:
            win.close()

    def test_daq_connect_initializes_from_existing_hardware_outputs(self) -> None:
        win = ui_mod.DaqXYWindow(
            dev_name="Dev1",
            ao_x="ao0",
            ao_y="ao1",
            mapping=MappingSettings(),
            devices=["Dev1"],
            channels_by_device={"Dev1": ["ao0", "ao1"]},
            demo_reason=None,
        )
        try:
            daq = self._connect_daq(win)
            self.assertAlmostEqual(win._vx, 7.0)
            self.assertAlmostEqual(win._vy, 1.25)
            self.assertIn("readback=measured", win.lbl_status.text())
            self.assertEqual(daq._daq.write_calls, [])
            self.assertTrue(win.chk_enable.isEnabled())
            self.assertFalse(win.btn_positioner_connect.isEnabled())
            self.assertEqual(win.lbl_positioner_status.text(), "Not configured")
        finally:
            win.close()

    def test_daq_enable_and_motion_ignore_unverified_anc300_state(self) -> None:
        win = ui_mod.DaqXYWindow(
            dev_name="Dev1",
            ao_x="ao0",
            ao_y="ao1",
            mapping=MappingSettings(),
            devices=["Dev1"],
            channels_by_device={"Dev1": ["ao0", "ao1"]},
            demo_reason=None,
        )
        try:
            self._connect_daq(win)
            win._on_positioner_connected("ANC300 test identity")
            win._positioner_busy = True
            win._update_positioner_controls()

            win.chk_enable.click()

            self.assertTrue(win._enabled)
            self.assertTrue(win.btn_right.isEnabled())
            target_before = (win._target_rx, win._target_ry)
            win.btn_right.click()
            self.assertNotEqual((win._target_rx, win._target_ry), target_before)
        finally:
            win.close()

    def test_daq_output_enable_control_is_visible_in_scanner_panel(self) -> None:
        win = ui_mod.DaqXYWindow(
            dev_name="Dev1",
            ao_x="ao0",
            ao_y="ao1",
            mapping=MappingSettings(),
            devices=["Dev1"],
            channels_by_device={"Dev1": ["ao0", "ao1"]},
            demo_reason=None,
        )
        try:
            win.show()
            self.app.processEvents()

            self.assertTrue(win.chk_enable.isVisible())
            self.assertIn("DAQ", win.chk_enable.text())
        finally:
            win.close()

    def test_daq_zero_waits_for_three_near_zero_readbacks(self) -> None:
        FakeDaqControl.initial_outputs = {"ao0": 0.008, "ao1": -0.006}
        win = ui_mod.DaqXYWindow("Dev1", "ao0", "ao1", MappingSettings(), ["Dev1"], {})
        try:
            daq = self._connect_daq(win)
            win._ground_daq_outputs()
            win._ramp_step()
            self.assertEqual(daq._daq.write_calls[-1], (0.0, 0.0))
            win._ramp_step()
            win._ramp_step()
            self.assertTrue(win._daq_ground_pending)
            win._ramp_step()
            self.assertFalse(win._daq_ground_pending)
            self.assertEqual(win._daq_ground_state, "GROUNDED")
        finally:
            win.close()

    def test_daq_ground_ramps_to_hardware_zero_without_anc300(self) -> None:
        win = ui_mod.DaqXYWindow(
            dev_name="Dev1",
            ao_x="ao0",
            ao_y="ao1",
            mapping=MappingSettings(rotation_enabled=True, rotation_deg=37.0),
            devices=["Dev1"],
            channels_by_device={"Dev1": ["ao0", "ao1"]},
            demo_reason=None,
        )
        try:
            daq = self._connect_daq(win)

            win._ground_daq_outputs()
            for _ in range(200):
                win._ramp_step()
                if win._daq_ground_state == "GROUNDED":
                    break

            self.assertEqual(daq._daq.write_calls[-1], (0.0, 0.0))
            self.assertEqual(win._daq_ground_state, "GROUNDED")
            self.assertFalse(win._positioner_connected)
            self.assertAlmostEqual(win._target_vx, 0.0)
            self.assertAlmostEqual(win._target_vy, 0.0)
            self.assertIn("DAQ AT ZERO", win.compact_lbl_scanner_state.text())
            win._enabled = True
            win._set_target_hw(1.0, 1.0)
            self.assertEqual(win._daq_ground_state, "READY")
        finally:
            win.close()

    def test_daq_ground_is_withheld_when_readback_is_uncertain(self) -> None:
        win = ui_mod.DaqXYWindow(
            dev_name="Dev1",
            ao_x="ao0",
            ao_y="ao1",
            mapping=MappingSettings(),
            devices=["Dev1"],
            channels_by_device={"Dev1": ["ao0", "ao1"]},
            demo_reason=None,
        )
        try:
            daq = self._connect_daq(win)
            daq._daq.fail_readback = True
            win._ground_daq_outputs()

            self.assertEqual(win._daq_ground_state, "FAULT")
            self.assertFalse(win._daq_ground_pending)
            self.assertEqual(daq._daq.write_calls, [])
        finally:
            win.close()

    def test_close_confirmation_starts_daq_only_ground_and_cancel_is_default(self) -> None:
        win = ui_mod.DaqXYWindow(
            dev_name="Dev1",
            ao_x="ao0",
            ao_y="ao1",
            mapping=MappingSettings(),
            devices=["Dev1"],
            channels_by_device={"Dev1": ["ao0", "ao1"]},
            demo_reason=None,
        )
        try:
            self._connect_daq(win)
            with mock.patch.dict(os.environ, {"QT_QPA_PLATFORM": "windows"}), mock.patch.object(
                ui_mod.QMessageBox,
                "question",
                return_value=ui_mod.QMessageBox.StandardButton.Cancel,
            ) as question:
                cancel_event = QCloseEvent()
                win.closeEvent(cancel_event)
            question.assert_called_once()
            self.assertFalse(cancel_event.isAccepted())
            self.assertFalse(win._close_pending)

            with mock.patch.dict(os.environ, {"QT_QPA_PLATFORM": "windows"}), mock.patch.object(
                ui_mod.QMessageBox,
                "question",
                return_value=ui_mod.QMessageBox.StandardButton.Close,
            ), mock.patch.object(win, "_ground_daq_outputs") as ground:
                close_event = QCloseEvent()
                win.closeEvent(close_event)
            self.assertFalse(close_event.isAccepted())
            self.assertTrue(win._close_pending)
            ground.assert_called_once_with()
        finally:
            win._close_pending = False
            win._close_approved = True
            win.close()

    def test_close_exits_only_after_verified_daq_zero(self) -> None:
        FakeDaqControl.initial_outputs = {"ao0": 0.20, "ao1": 0.10}
        win = ui_mod.DaqXYWindow(
            dev_name="Dev1", ao_x="ao0", ao_y="ao1", mapping=MappingSettings(),
            devices=["Dev1"], channels_by_device={"Dev1": ["ao0", "ao1"]}, demo_reason=None,
        )
        try:
            daq = self._connect_daq(win)
            with mock.patch.dict(os.environ, {"QT_QPA_PLATFORM": "windows"}), mock.patch.object(
                ui_mod.QMessageBox, "question", return_value=ui_mod.QMessageBox.StandardButton.Close,
            ), mock.patch.object(ui_mod.QTimer, "singleShot", side_effect=lambda _ms, callback: callback()), mock.patch.object(
                win, "close", wraps=win.close,
            ) as close:
                event = QCloseEvent()
                win.closeEvent(event)
                self.assertFalse(close.called)
                for _ in range(20):
                    win._ramp_step()
                    if close.called:
                        break
            self.assertTrue(close.called)
            self.assertEqual(daq._daq.write_calls[-1], (0.0, 0.0))
            self.assertEqual(win._daq_ground_state, "GROUNDED")
        finally:
            win._close_pending = False
            win._close_approved = True
            win.close()

    def test_close_during_positioner_operation_stays_open_without_daq_ground(self) -> None:
        win = ui_mod.DaqXYWindow(
            dev_name="Dev1", ao_x="ao0", ao_y="ao1", mapping=MappingSettings(),
            devices=["Dev1"], channels_by_device={"Dev1": ["ao0", "ao1"]}, demo_reason=None,
        )
        try:
            self._connect_daq(win)
            win._positioner_connected = True
            win._positioner_settings = ui_mod.PositionerSettings(enabled=True, port="COM4")
            win._positioner_busy = True
            with mock.patch.dict(os.environ, {"QT_QPA_PLATFORM": "windows"}), mock.patch.object(
                ui_mod.QMessageBox, "question", return_value=ui_mod.QMessageBox.StandardButton.Close,
            ), mock.patch.object(win, "_ground_daq_outputs") as ground:
                event = QCloseEvent()
                win.closeEvent(event)
            self.assertFalse(event.isAccepted())
            self.assertFalse(win._close_pending)
            ground.assert_not_called()
        finally:
            win._close_pending = False
            win._close_approved = True
            win.close()

    def test_stop_ramp_cancels_pending_close(self) -> None:
        win = ui_mod.DaqXYWindow(
            dev_name="Dev1", ao_x="ao0", ao_y="ao1", mapping=MappingSettings(),
            devices=["Dev1"], channels_by_device={"Dev1": ["ao0", "ao1"]}, demo_reason=None,
        )
        try:
            self._connect_daq(win)
            with mock.patch.dict(os.environ, {"QT_QPA_PLATFORM": "windows"}), mock.patch.object(
                ui_mod.QMessageBox, "question", return_value=ui_mod.QMessageBox.StandardButton.Close,
            ):
                event = QCloseEvent()
                win.closeEvent(event)
            self.assertTrue(win._close_pending)
            win._stop_scanner_ramp()
            self.assertFalse(win._close_pending)
            self.assertFalse(win._daq_ground_pending)
        finally:
            win._close_pending = False
            win._close_approved = True
            win.close()

    def test_daq_ground_mid_ramp_readback_failure_stops_without_more_writes(self) -> None:
        FakeDaqControl.initial_outputs = {"ao0": 1.0, "ao1": 1.0}
        win = ui_mod.DaqXYWindow(
            dev_name="Dev1", ao_x="ao0", ao_y="ao1", mapping=MappingSettings(),
            devices=["Dev1"], channels_by_device={"Dev1": ["ao0", "ao1"]}, demo_reason=None,
        )
        try:
            daq = self._connect_daq(win)
            win._ground_daq_outputs()
            win._ramp_step()
            writes_before_failure = len(daq._daq.write_calls)
            daq._daq.fail_readback = True
            win._ramp_step()
            self.assertFalse(win._daq_ground_pending)
            self.assertEqual(len(daq._daq.write_calls), writes_before_failure + 1)
            win._ramp_step()
            self.assertEqual(len(daq._daq.write_calls), writes_before_failure + 1)
        finally:
            win.close()

    def test_daq_ground_stuck_nonzero_feedback_is_bounded(self) -> None:
        class StuckDaq(FakeDaqControl):
            def write_x(self) -> None:
                self.write_calls.append(tuple(float(v) for v in self.x_values))
                self.read_y()

        with mock.patch.object(ui_mod, "_RealDaqControl", StuckDaq):
            win = ui_mod.DaqXYWindow(
                dev_name="Dev1", ao_x="ao0", ao_y="ao1", mapping=MappingSettings(),
                devices=["Dev1"], channels_by_device={"Dev1": ["ao0", "ao1"]}, demo_reason=None,
            )
            try:
                daq = self._connect_daq(win)
                win._ground_daq_outputs()
                for _ in range(ui_mod.ZERO_VERIFY_MAX_ATTEMPTS + 60):
                    win._ramp_step()
                    if not win._daq_ground_pending:
                        break
                self.assertFalse(win._daq_ground_pending)
                self.assertEqual(win._daq_ground_state, "FAULT")
                writes = len(daq._daq.write_calls)
                win._ramp_step()
                self.assertEqual(len(daq._daq.write_calls), writes)
            finally:
                win.close()

    def test_out_of_range_readback_blocks_movement_and_zero_without_writes(self) -> None:
        for voltage in (-2.0, 12.0):
            for operation in ("move", "zero"):
                with self.subTest(voltage=voltage, operation=operation):
                    FakeDaqControl.initial_outputs = {"ao0": voltage, "ao1": 1.0}
                    win = ui_mod.DaqXYWindow("Dev1", "ao0", "ao1", MappingSettings(), ["Dev1"], {})
                    try:
                        daq = self._connect_daq(win)
                        self.assertEqual(win._vx, voltage)
                        if operation == "zero":
                            win._close_pending = True
                            win._ground_daq_outputs()
                        else:
                            win.chk_enable.setChecked(True)
                            win._set_target_hw(2.0, 2.0)
                        win._ramp_step()
                        self.assertEqual(daq._daq.write_calls, [])
                        self.assertEqual(win._daq_ground_state, "FAULT")
                        self.assertFalse(win._ramp_timer.isActive())
                        self.assertFalse(win._daq_ground_pending)
                        self.assertFalse(win._close_pending)
                    finally:
                        win._close_pending = False
                        win.close()

    def test_negative_feedback_after_zero_command_never_verifies_or_closes(self) -> None:
        class NegativeAfterZero(_CommandOnlyDaq):
            initial_outputs = {"ao0": 0.10, "ao1": 0.10}

            def write_x(self) -> None:
                super().write_x()
                if self.write_calls[-1] == (0.0, 0.0):
                    self.hardware.update(ao0=-0.5, ao1=-0.5)

        with mock.patch.object(ui_mod, "_RealDaqControl", NegativeAfterZero):
            win = ui_mod.DaqXYWindow("Dev1", "ao0", "ao1", MappingSettings(), ["Dev1"], {})
            try:
                daq = self._connect_daq(win)
                with mock.patch.object(ui_mod.QTimer, "singleShot") as deferred_close:
                    win._close_pending = True
                    win._ground_daq_outputs()
                    for _ in range(100):
                        win._ramp_step()
                        if not win._daq_ground_pending:
                            break
                    deferred_close.assert_not_called()
                self.assertEqual(daq._daq.write_calls[-1], (0.0, 0.0))
                self.assertEqual((win._vx, win._vy), (-0.5, -0.5))
                self.assertEqual(win._daq_ground_state, "FAULT")
                self.assertFalse(win._daq_ground_pending)
                self.assertFalse(win._close_pending)
            finally:
                win._close_pending = False
                win.close()

    def test_normal_ramp_with_adc_offset_finishes_without_rewriting_target(self) -> None:
        _OffsetReadbackDaq.initial_outputs = {"ao0": 1.0, "ao1": 1.0}
        with mock.patch.object(ui_mod, "_RealDaqControl", _OffsetReadbackDaq):
            win = ui_mod.DaqXYWindow("Dev1", "ao0", "ao1", MappingSettings(), ["Dev1"], {})
            try:
                daq = self._connect_daq(win)
                initial = (win._vx, win._vy)
                win.chk_enable.setChecked(True)
                win._set_target_hw(1.2, 1.3)
                for _ in range(100):
                    win._ramp_step()
                    if not win._ramp_timer.isActive():
                        break
                commands = daq._daq.write_calls
                self.assertFalse(win._ramp_timer.isActive())
                self.assertTrue(win._enabled)
                self.assertEqual(commands[-1], (1.2, 1.3))
                self.assertEqual(commands.count((1.2, 1.3)), 1)
                self.assertAlmostEqual(win._vx, 1.201)
                self.assertAlmostEqual(win._vy, 1.301)
                for previous, current in zip([initial] + commands, commands):
                    self.assertLessEqual(math.dist(previous, current), win.ramp.step_v + 1e-12)
            finally:
                win.close()

    def test_normal_ramp_outside_readback_tolerance_fails_after_bounded_reads(self) -> None:
        class LargeOffset(_CommandOnlyDaq):
            initial_outputs = {"ao0": 1.0, "ao1": 1.0}

            def read_y(self) -> None:
                super().read_y()
                self.y_values = [value + 0.1 for value in self.y_values]

        with mock.patch.object(ui_mod, "_RealDaqControl", LargeOffset):
            win = ui_mod.DaqXYWindow("Dev1", "ao0", "ao1", MappingSettings(), ["Dev1"], {})
            try:
                daq = self._connect_daq(win)
                win.chk_enable.setChecked(True)
                win._set_target_hw(1.2, 1.2)
                for _ in range(100):
                    win._ramp_step()
                    if not win._ramp_timer.isActive():
                        break
                self.assertFalse(win._ramp_timer.isActive())
                self.assertFalse(win._enabled)
                self.assertEqual(win._daq_ground_state, "FAULT")
                self.assertEqual(daq._daq.write_calls[-1], (1.2, 1.2))
                self.assertEqual(daq._daq.write_calls.count((1.2, 1.2)), 1)
            finally:
                win.close()

    def test_target_change_with_adc_offset_keeps_each_command_within_step(self) -> None:
        _OffsetReadbackDaq.initial_outputs = {"ao0": 1.0, "ao1": 1.0}
        with mock.patch.object(ui_mod, "_RealDaqControl", _OffsetReadbackDaq):
            win = ui_mod.DaqXYWindow("Dev1", "ao0", "ao1", MappingSettings(), ["Dev1"], {})
            try:
                daq = self._connect_daq(win)
                initial = (win._vx, win._vy)
                win.chk_enable.setChecked(True)
                win._set_target_hw(2.0, 2.0)
                for _ in range(3):
                    win._ramp_step()
                win._set_target_hw(0.8, 1.2)
                for _ in range(100):
                    win._ramp_step()
                    if not win._ramp_timer.isActive():
                        break
                commands = daq._daq.write_calls
                self.assertFalse(win._ramp_timer.isActive())
                self.assertEqual(commands[-1], (0.8, 1.2))
                for previous, current in zip([initial] + commands, commands):
                    self.assertLessEqual(math.dist(previous, current), win.ramp.step_v + 1e-12)
            finally:
                win.close()

    def test_nonfinite_feedback_during_motion_stops_further_writes(self) -> None:
        class NonfiniteAfterWrite(_CommandOnlyDaq):
            initial_outputs = {"ao0": 1.0, "ao1": 1.0}

            def write_x(self) -> None:
                super().write_x()
                self.hardware.update(ao0=float("nan"), ao1=float("inf"))

        for operation in ("move", "zero"):
            with self.subTest(operation=operation), mock.patch.object(ui_mod, "_RealDaqControl", NonfiniteAfterWrite):
                win = ui_mod.DaqXYWindow("Dev1", "ao0", "ao1", MappingSettings(), ["Dev1"], {})
                try:
                    daq = self._connect_daq(win)
                    if operation == "zero":
                        win._ground_daq_outputs()
                    else:
                        win.chk_enable.setChecked(True)
                        win._set_target_hw(2.0, 2.0)
                    win._ramp_step()
                    self.assertTrue(win._readback_uncertain)
                    self.assertTrue(math.isfinite(win._vx) and math.isfinite(win._vy))
                    self.assertFalse(win._ramp_timer.isActive())
                    self.assertFalse(win._enabled)
                    writes = len(daq._daq.write_calls)
                    win._ramp_step()
                    self.assertEqual(len(daq._daq.write_calls), writes)
                finally:
                    win.close()

    def test_noisy_nonprogressing_zero_feedback_is_bounded(self) -> None:
        class NoisyStuck(_CommandOnlyDaq):
            initial_outputs = {"ao0": 1.0, "ao1": 1.0}

            def __init__(self, device_name: str) -> None:
                self.read_count = 0
                super().__init__(device_name)

            def read_y(self) -> None:
                self.read_count += 1
                self.y_values = [1.0 + (self.read_count % 2) * 0.001] * len(self._ordered_addresses)

            def write_x(self) -> None:
                self.write_calls.append(tuple(float(v) for v in self.x_values))

        with mock.patch.object(ui_mod, "_RealDaqControl", NoisyStuck):
            win = ui_mod.DaqXYWindow("Dev1", "ao0", "ao1", MappingSettings(), ["Dev1"], {})
            try:
                daq = self._connect_daq(win)
                win._ground_daq_outputs()
                for _ in range(100):
                    win._ramp_step()
                    if not win._daq_ground_pending:
                        break
                self.assertFalse(win._daq_ground_pending)
                self.assertFalse(win._ramp_timer.isActive())
                self.assertEqual(win._daq_ground_state, "FAULT")
                writes = len(daq._daq.write_calls)
                self.assertLess(writes, 100)
                win._ramp_step()
                self.assertEqual(len(daq._daq.write_calls), writes)
            finally:
                win.close()

    def test_zero_allows_a_full_voltage_range_ramp(self) -> None:
        FakeDaqControl.initial_outputs = {"ao0": 10.0, "ao1": 10.0}
        win = ui_mod.DaqXYWindow("Dev1", "ao0", "ao1", MappingSettings(), ["Dev1"], {})
        try:
            daq = self._connect_daq(win)
            with mock.patch.object(ui_mod.time, "monotonic", return_value=100.0) as monotonic:
                win._ground_daq_outputs()
                for _ in range(400):
                    monotonic.return_value += win.ramp.dwell_ms / 1000.0
                    win._ramp_step()
                    if not win._daq_ground_pending:
                        break
                self.assertGreater(monotonic.return_value - 100.0, 28.0)
            self.assertEqual(win._daq_ground_state, "GROUNDED")
            self.assertEqual(daq._daq.write_calls[-1], (0.0, 0.0))
            self.assertGreater(len(daq._daq.write_calls), 280)
            self.assertFalse(win._ramp_timer.isActive())
        finally:
            win.close()

    def test_expired_ramp_deadline_stops_before_another_write(self) -> None:
        for operation in ("move", "zero"):
            with self.subTest(operation=operation):
                win = ui_mod.DaqXYWindow("Dev1", "ao0", "ao1", MappingSettings(), ["Dev1"], {})
                try:
                    daq = self._connect_daq(win)
                    with mock.patch.object(ui_mod.time, "monotonic", return_value=100.0) as monotonic:
                        if operation == "zero":
                            win._ground_daq_outputs()
                        else:
                            win.chk_enable.setChecked(True)
                            win._set_target_hw(8.0, 2.0)
                        win._ramp_step()
                        writes = len(daq._daq.write_calls)
                        self.assertIsNotNone(win._ramp_deadline)
                        monotonic.return_value = win._ramp_deadline + 0.001
                        win._ramp_step()
                    self.assertFalse(win._ramp_timer.isActive())
                    self.assertFalse(win._enabled)
                    self.assertEqual(win._daq_ground_state, "FAULT")
                    self.assertEqual(len(daq._daq.write_calls), writes)
                finally:
                    win.close()

    def test_mapping_only_change_stops_offset_ramp_without_compensating_write(self) -> None:
        _OffsetReadbackDaq.initial_outputs = {"ao0": 1.0, "ao1": 1.0}
        with mock.patch.object(ui_mod, "_RealDaqControl", _OffsetReadbackDaq):
            win = ui_mod.DaqXYWindow(
                "Dev1", "ao0", "ao1", MappingSettings(), ["Dev1"], {"Dev1": ["ao0", "ao1"]},
            )
            try:
                daq = self._connect_daq(win)
                win.chk_enable.setChecked(True)
                win._set_target_hw(2.0, 2.0)
                win._ramp_step()
                writes = list(daq._daq.write_calls)
                win.chk_inv_x.setChecked(True)
                with mock.patch.object(ui_mod, "_save_persisted_mapping"):
                    win._on_apply_mapping()
                self.assertFalse(win._ramp_timer.isActive())
                self.assertEqual(daq._daq.write_calls, writes)
                self.assertEqual((win._target_vx, win._target_vy), (win._vx, win._vy))
            finally:
                win.close()

    def test_apply_mapping_save_failure_keeps_outputs_unchanged_and_ramp_stopped(self) -> None:
        win = ui_mod.DaqXYWindow(
            dev_name="Dev1",
            ao_x="ao0",
            ao_y="ao1",
            mapping=MappingSettings(),
            devices=["Dev1", "Dev2"],
            channels_by_device={"Dev1": ["ao0", "ao1"], "Dev2": ["ao0", "ao1"]},
            demo_reason=None,
        )
        try:
            old_daq = self._connect_daq(win)
            win.chk_enable.setChecked(True)
            win._set_target_hw(9.0, 2.5)
            self.assertTrue(win._ramp_timer.isActive())

            win.cmb_device.setCurrentText("Dev2")
            win.cmb_x_ch.setCurrentText("ao0")
            win.cmb_y_ch.setCurrentText("ao1")

            with mock.patch.object(ui_mod, "_save_persisted_mapping", side_effect=OSError("disk full")):
                win._on_apply_mapping()

            self.assertEqual(win._selected_device, "Dev2")
            self.assertEqual(win._daq.dev_name, "Dev2")
            self.assertFalse(win._ramp_timer.isActive())
            self.assertAlmostEqual(win._target_vx, win._vx)
            self.assertAlmostEqual(win._target_vy, win._vy)
            self.assertEqual(old_daq._daq.write_calls, [])
            self.assertEqual(win._daq._daq.write_calls, [])
        finally:
            win.close()

    def test_failed_reconnect_restores_previous_ramp_without_writing(self) -> None:
        win = ui_mod.DaqXYWindow(
            dev_name="Dev1",
            ao_x="ao0",
            ao_y="ao1",
            mapping=MappingSettings(),
            devices=["Dev1", "Dev2"],
            channels_by_device={"Dev1": ["ao0", "ao1"], "Dev2": ["ao0", "ao1"]},
            demo_reason=None,
        )
        try:
            old_daq = self._connect_daq(win)
            win.chk_enable.setChecked(True)
            win._set_target_hw(9.0, 2.5)
            self.assertTrue(win._ramp_timer.isActive())

            win.cmb_device.setCurrentText("Dev2")
            win.cmb_x_ch.setCurrentText("ao0")
            win.cmb_y_ch.setCurrentText("ao1")

            with (
                mock.patch.object(ui_mod, "DaqInterface", side_effect=RuntimeError("connect failed")),
                mock.patch.object(ui_mod.QMessageBox, "warning"),
            ):
                win._on_apply_mapping()

            self.assertIs(win._daq, old_daq)
            self.assertEqual(win._selected_device, "Dev1")
            self.assertTrue(win._ramp_timer.isActive())
            self.assertEqual(old_daq._daq.write_calls, [])
        finally:
            win.close()

    def test_closing_during_ramp_preserves_last_actual_outputs(self) -> None:
        win = ui_mod.DaqXYWindow(
            dev_name="Dev1",
            ao_x="ao0",
            ao_y="ao1",
            mapping=MappingSettings(),
            devices=["Dev1"],
            channels_by_device={"Dev1": ["ao0", "ao1"]},
            demo_reason=None,
        )
        daq = self._connect_daq(win)
        win.chk_enable.setChecked(True)
        win._set_target_hw(9.0, 2.5)
        self.assertTrue(win._ramp_timer.isActive())
        outputs_before_close = dict(daq._daq.hardware)
        writes_before_close = list(daq._daq.write_calls)

        win.close()

        self.assertFalse(win._ramp_timer.isActive())
        self.assertEqual(daq._daq.hardware, outputs_before_close)
        self.assertEqual(daq._daq.write_calls, writes_before_close)

    def test_compact_mode_switch_preserves_state_and_does_not_write(self) -> None:
        win = ui_mod.DaqXYWindow(
            dev_name="Dev1",
            ao_x="ao0",
            ao_y="ao1",
            mapping=MappingSettings(),
            devices=["Dev1"],
            channels_by_device={"Dev1": ["ao0", "ao1"]},
            demo_reason=None,
        )
        try:
            daq = self._connect_daq(win)
            win.setGeometry(80, 90, 900, 600)
            win.show()
            self.app.processEvents()
            full_geometry = win.geometry()
            win.chk_enable.setChecked(True)
            original_target = (win._target_rx, win._target_ry)

            win._enter_compact_mode()
            self.app.processEvents()

            self.assertTrue(win._compact_mode)
            self.assertIs(win._view_stack.currentWidget(), win._compact_page)
            self.assertEqual(win.size(), win._compact_size_for_tab(0))
            screen_center = win.screen().availableGeometry().center()
            compact_center = win.frameGeometry().center()
            self.assertLessEqual(abs(compact_center.x() - screen_center.x()), 3)
            self.assertLessEqual(abs(compact_center.y() - screen_center.y()), 3)
            self.assertTrue(win.windowFlags() & Qt.WindowType.WindowStaysOnTopHint)
            self.assertTrue(win._enabled)
            self.assertEqual((win._target_rx, win._target_ry), original_target)
            self.assertEqual(daq._daq.write_calls, [])

            win._exit_compact_mode()
            self.app.processEvents()

            self.assertFalse(win._compact_mode)
            self.assertIs(win._view_stack.currentWidget(), win._full_page)
            self.assertEqual(win.size(), full_geometry.size())
            screen_center = win.screen().availableGeometry().center()
            window_center = win.frameGeometry().center()
            self.assertLessEqual(abs(window_center.x() - screen_center.x()), 3)
            self.assertLessEqual(abs(window_center.y() - screen_center.y()), 3)
            self.assertFalse(win.isMaximized())
            self.assertFalse(win.isFullScreen())
            self.assertTrue(win._enabled)
            self.assertEqual((win._target_rx, win._target_ry), original_target)
            self.assertEqual(daq._daq.write_calls, [])
        finally:
            win.close()

    def test_compact_voltage_readout_tracks_hardware_without_writing(self) -> None:
        win = ui_mod.DaqXYWindow(
            "Dev1", "ao0", "ao1", MappingSettings(invert_x=True), ["Dev1"], {}
        )
        try:
            daq = self._connect_daq(win)
            win.show()
            win._enter_compact_mode()
            self.app.processEvents()

            self.assertTrue(win.compact_lbl_hw_value.isVisible())
            self.assertIn("X 7.000 V / Y 1.250 V", win.compact_lbl_hw_value.text())
            daq._daq.hardware.update(ao0=2.345, ao1=9.876)
            win._refresh_from_hardware()
            win._sync_ui()
            self.assertIn("X 2.345 V / Y 9.876 V", win.compact_lbl_hw_value.text())
            self.assertEqual(daq._daq.write_calls, [])
        finally:
            win.close()

    def test_compact_voltage_readout_marks_cached_and_disconnected_values(self) -> None:
        win = ui_mod.DaqXYWindow("Dev1", "ao0", "ao1", MappingSettings(), ["Dev1"], {})
        try:
            self.assertIn("X -- V / Y -- V", win.compact_lbl_hw_value.text())
            daq = self._connect_daq(win)
            daq._daq.fail_readback = True
            win._refresh_from_hardware()
            win._sync_ui()
            self.assertIn("cached", win.compact_lbl_hw_value.text().lower())
            self.assertIn("X 7.000 V / Y 1.250 V", win.compact_lbl_hw_value.text())

            win._on_daq_connect_clicked()
            self.assertIn("X -- V / Y -- V", win.compact_lbl_hw_value.text())
            self.assertNotIn("7.000", win.compact_lbl_hw_value.text())
            self.assertEqual(daq._daq.write_calls, [])
        finally:
            win.close()

    def test_compact_buttons_nudge_in_all_real_space_directions(self) -> None:
        win = ui_mod.DaqXYWindow(
            dev_name="Dev1",
            ao_x="ao0",
            ao_y="ao1",
            mapping=MappingSettings(),
            devices=["Dev1"],
            channels_by_device={"Dev1": ["ao0", "ao1"]},
            demo_reason=None,
        )
        try:
            self._connect_daq(win)
            win.chk_enable.setChecked(True)
            win._enter_compact_mode()
            start_x, start_y = win._target_rx, win._target_ry

            win.compact_btn_left.click()
            self.assertAlmostEqual(win._target_rx, start_x - ui_mod.STEP_PER_MOVE)
            self.assertAlmostEqual(win._target_ry, start_y)
            win.compact_btn_right.click()
            self.assertAlmostEqual(win._target_rx, start_x)
            self.assertAlmostEqual(win._target_ry, start_y)
            win.compact_btn_up.click()
            self.assertAlmostEqual(win._target_rx, start_x)
            self.assertAlmostEqual(win._target_ry, start_y + ui_mod.STEP_PER_MOVE)
            win.compact_btn_down.click()
            self.assertAlmostEqual(win._target_rx, start_x)
            self.assertAlmostEqual(win._target_ry, start_y)
            win.compact_btn_center.click()
            self.assertEqual((win._target_rx, win._target_ry), (5.0, 5.0))
        finally:
            win.close()

    def test_expand_after_maximized_window_restores_normal_size(self) -> None:
        win = ui_mod.DaqXYWindow(
            dev_name="Dev1",
            ao_x="ao0",
            ao_y="ao1",
            mapping=MappingSettings(),
            devices=["Dev1"],
            channels_by_device={"Dev1": ["ao0", "ao1"]},
            demo_reason=None,
        )
        try:
            win.resize(640, 480)
            win.show()
            self.app.processEvents()
            normal_size = win.size()
            win.showMaximized()
            self.app.processEvents()
            self.assertTrue(win.isMaximized())

            win._enter_compact_mode()
            self.app.processEvents()
            win._exit_compact_mode()
            self.app.processEvents()

            self.assertFalse(win.isMaximized())
            self.assertFalse(win.isFullScreen())
            self.assertEqual(win.size(), normal_size)
            screen_center = win.screen().availableGeometry().center()
            window_center = win.frameGeometry().center()
            self.assertLessEqual(abs(window_center.x() - screen_center.x()), 3)
            self.assertLessEqual(abs(window_center.y() - screen_center.y()), 3)
        finally:
            win.close()

    def test_compact_arrows_are_disabled_while_output_is_off(self) -> None:
        win = ui_mod.DaqXYWindow(
            dev_name="Dev1",
            ao_x="ao0",
            ao_y="ao1",
            mapping=MappingSettings(),
            devices=["Dev1"],
            channels_by_device={"Dev1": ["ao0", "ao1"]},
            demo_reason=None,
        )
        try:
            win._enter_compact_mode()
            buttons = (
                win.compact_btn_center,
                win.compact_btn_left,
                win.compact_btn_right,
                win.compact_btn_up,
                win.compact_btn_down,
            )
            self.assertTrue(all(not button.isEnabled() for button in buttons))
            self.assertTrue(win.btn_expand.isEnabled())
            self.assertIsNone(win._daq)
        finally:
            win.close()

    def test_compact_positioner_is_safe_when_not_configured(self) -> None:
        win = ui_mod.DaqXYWindow(
            dev_name="Dev1",
            ao_x="ao0",
            ao_y="ao1",
            mapping=MappingSettings(),
            devices=["Dev1"],
            channels_by_device={"Dev1": ["ao0", "ao1"]},
            demo_reason=None,
        )
        try:
            win._enter_compact_mode()
            win.compact_tabs.setCurrentIndex(1)
            self.app.processEvents()

            self.assertEqual(win.compact_lbl_positioner_status.text(), "Not configured")
            self.assertFalse(win.compact_btn_positioner_connect.isEnabled())
            self.assertFalse(win.compact_btn_pos_left.isEnabled())
            self.assertFalse(win.compact_btn_pos_toward.isEnabled())
            self.assertFalse(win.compact_btn_positioner_stop.isEnabled())
            self.assertIsNone(win._daq)
        finally:
            win.close()

    def test_compact_positioner_buttons_emit_mapped_move(self) -> None:
        win = ui_mod.DaqXYWindow(
            dev_name="Dev1",
            ao_x="ao0",
            ao_y="ao1",
            mapping=MappingSettings(),
            devices=["Dev1"],
            channels_by_device={"Dev1": ["ao0", "ao1"]},
            demo_reason=None,
        )
        try:
            win._positioner_settings = ui_mod.PositionerSettings(enabled=True, port="COM4")
            win._positioner_connected = True
            win._positioner_ready = True
            win._update_positioner_controls()
            win._enter_compact_mode()
            win.compact_tabs.setCurrentIndex(1)
            win.compact_spn_positioner_steps.setValue(17)
            emitted: list[tuple[object, str, str, int]] = []
            win._positioner_move_requested.connect(
                lambda settings, axis, direction, steps: emitted.append((settings, axis, direction, steps))
            )

            win.compact_btn_pos_left.click()

            self.assertEqual(emitted[-1][1:], ("x", "left", 17))
            self.assertTrue(win._positioner_busy)
            self.assertIsNone(win._daq)
        finally:
            win.close()

    def test_compact_positioner_controls_are_not_cropped(self) -> None:
        win = ui_mod.DaqXYWindow(
            dev_name="Dev1",
            ao_x="ao0",
            ao_y="ao1",
            mapping=MappingSettings(),
            devices=["Dev1"],
            channels_by_device={"Dev1": ["ao0", "ao1"]},
            demo_reason=None,
        )
        try:
            win.show()
            win._enter_compact_mode()
            win.compact_tabs.setCurrentIndex(1)
            self.app.processEvents()

            self.assertEqual(win.size(), win._compact_size_for_tab(1))
            controls = (
                win.compact_btn_pos_left,
                win.compact_btn_pos_right,
                win.compact_btn_pos_up,
                win.compact_btn_pos_down,
                win.compact_btn_pos_away,
                win.compact_btn_pos_toward,
                win.compact_btn_positioner_stop,
                win.compact_btn_positioner_ground,
                win.compact_btn_positioner_enable,
            )
            page_rect = win._compact_page.rect()
            for button in controls:
                self.assertTrue(button.isVisible())
                self.assertGreaterEqual(button.height(), 38)
                top_left = button.mapTo(win._compact_page, QPoint(0, 0))
                bottom_right = button.mapTo(
                    win._compact_page,
                    QPoint(button.width() - 1, button.height() - 1),
                )
                self.assertTrue(page_rect.contains(top_left))
                self.assertTrue(page_rect.contains(bottom_right))

            self.assertEqual(
                win.compact_btn_positioner_ground.geometry().y(),
                win.compact_btn_positioner_enable.geometry().y(),
            )
        finally:
            win.close()

    def test_compact_arrow_key_nudges_and_escape_restores_full_view(self) -> None:
        win = ui_mod.DaqXYWindow(
            dev_name="Dev1",
            ao_x="ao0",
            ao_y="ao1",
            mapping=MappingSettings(),
            devices=["Dev1"],
            channels_by_device={"Dev1": ["ao0", "ao1"]},
            demo_reason=None,
        )
        try:
            self._connect_daq(win)
            win.chk_enable.setChecked(True)
            win.show()
            win._enter_compact_mode()
            win.activateWindow()
            self.app.processEvents()
            start_y = win._target_ry

            QTest.keyClick(win, Qt.Key.Key_Up)
            self.assertAlmostEqual(win._target_ry, start_y + ui_mod.STEP_PER_MOVE)

            QTest.keyClick(win, Qt.Key.Key_Escape)
            self.assertFalse(win._compact_mode)
            self.assertIs(win._view_stack.currentWidget(), win._full_page)
        finally:
            win.close()


if __name__ == "__main__":
    unittest.main()
