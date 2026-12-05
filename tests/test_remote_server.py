"""Compact tests for the loopback remote-control server."""

from __future__ import annotations

import json
import os
import pathlib
import sys
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "src"))

from PySide6.QtCore import QCoreApplication
from PySide6.QtNetwork import QHostAddress, QTcpSocket
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

import daq_xy_qt_readback.daq_xy_qt_readback as ui_mod
from daq_xy_qt_readback.coordinate_transform import MappingSettings
from daq_xy_qt_readback.remote_server import RemoteControlServer
from tests.test_daq_xy_qt_readback import _CommandOnlyDaq


class RemoteServerTests(unittest.TestCase):
    def setUp(self) -> None:
        _CommandOnlyDaq.initial_outputs = {"ao0": 0.0, "ao1": 0.0}
        _CommandOnlyDaq.fail_readback = False
        self._patches = [
            mock.patch.object(ui_mod, "_RealDaqControl", _CommandOnlyDaq),
            mock.patch.object(
                ui_mod, "load_positioner_settings", return_value=ui_mod.PositionerSettings(enabled=False)
            ),
        ]
        for p in self._patches:
            p.start()
        self.app = QApplication.instance() or QApplication([])
        self.win = ui_mod.DaqXYWindow("Dev1", "ao0", "ao1", MappingSettings(), ["Dev1"], {})
        self.srv = RemoteControlServer(self.win, 0)
        self.assertTrue(self.srv.start())
        self.sock = QTcpSocket()
        self.sock.connectToHost(QHostAddress.SpecialAddress.LocalHost, self.srv.port)
        self.assertTrue(self.sock.waitForConnected(2000))
        self.buf = b""

    def tearDown(self) -> None:
        self.sock.abort()
        self.win.close()
        for p in self._patches:
            p.stop()

    def _send(self, rid: int, method: str, **params: float) -> None:
        self.sock.write(json.dumps({"id": rid, "method": method, "params": params}).encode() + b"\n")

    def _recv(self, timeout_ms: int = 5000) -> dict | None:
        waited = 0
        while b"\n" not in self.buf and waited < timeout_ms:
            QTest.qWait(10)
            waited += 10
            self.buf += bytes(self.sock.readAll())
        if b"\n" not in self.buf:
            return None
        line, self.buf = self.buf.split(b"\n", 1)
        return json.loads(line)

    def test_ping_and_gating(self) -> None:
        self._send(1, "ping")
        self.assertEqual(self._recv()["result"]["protocol"], 1)
        self._send(2, "move_real", x=1.0, y=1.0)
        self.assertEqual(self._recv()["error"]["code"], "not_connected")
        self.win._on_daq_connect_clicked()
        self.assertTrue(self.win._daq_connected)
        self._send(3, "move_real", x=1.0, y=1.0)
        self.assertEqual(self._recv()["error"]["code"], "output_disabled")

    def test_move_reply_only_after_target_reached(self) -> None:
        self.win._on_daq_connect_clicked()
        self.win.chk_enable.setChecked(True)
        self._send(1, "move_real", x=1.0, y=1.0)
        while self.srv._pending is None:
            QTest.qWait(5)
        self.assertTrue(self.win._ramp_timer.isActive())
        self.buf += bytes(self.sock.readAll())
        self.assertEqual(self.buf, b"")
        reply = self._recv()
        self.assertTrue(reply["ok"], reply)
        self.assertFalse(self.win._ramp_timer.isActive())
        mx, my = reply["result"]["measured_real"]
        self.assertAlmostEqual(mx, 1.0, delta=0.011)
        self.assertAlmostEqual(my, 1.0, delta=0.011)
        self._send(2, "move_real", x=50.0, y=1.0)
        self.assertEqual(self._recv()["error"]["code"], "out_of_range")


if __name__ == "__main__":
    unittest.main()
