"""Loopback-only JSON command server for driving the scanner from another program.

The server never touches the DAQ. It forwards requests to the window through a
narrow interface (``remote_state``, ``remote_move_real``, ``remote_stop`` and
the ``remote_target_reached`` / ``remote_move_aborted`` signals), so remote
moves follow exactly the same path as manual ones.
"""

from __future__ import annotations

import json
import math
from typing import Any

from PySide6.QtCore import QObject, Signal
from PySide6.QtNetwork import QHostAddress, QTcpServer, QTcpSocket

from ._version import __version__

DEFAULT_PORT = 8765
PROTOCOL_VERSION = 1
_MAX_LINE_BYTES = 1 << 20

_MESSAGES = {
    "not_connected": "The DAQ is not connected.",
    "output_disabled": "DAQ output control is not enabled.",
    "out_of_range": "The target is outside the reachable range.",
    "busy": "Another move or DAQ operation is still in progress.",
}


class RemoteControlServer(QObject):
    """Newline-delimited JSON server bound to 127.0.0.1 only."""

    status_changed = Signal(str, str)  # (text, chip state)

    def __init__(self, window: Any, port: int = DEFAULT_PORT) -> None:
        super().__init__(window)
        self._window = window
        self._requested_port = int(port)
        self._server = QTcpServer(self)
        self._server.newConnection.connect(self._on_new_connection)
        self._buffers: dict[QTcpSocket, bytearray] = {}
        self._pending: tuple[QTcpSocket, Any] | None = None
        window.remote_target_reached.connect(self._on_reached)
        window.remote_move_aborted.connect(self._on_aborted)

    @property
    def port(self) -> int:
        return int(self._server.serverPort())

    def start(self) -> bool:
        if not self._server.listen(QHostAddress.SpecialAddress.LocalHost, self._requested_port):
            self.status_changed.emit(f"Remote: port {self._requested_port} unavailable", "warning")
            return False
        self._emit_status()
        return True

    def stop(self) -> None:
        self._pending = None
        for sock in list(self._buffers):
            sock.close()
        self._buffers.clear()
        self._server.close()
        self.status_changed.emit("Remote: off", "off")

    # ---- connection handling ----

    def _emit_status(self) -> None:
        n = len(self._buffers)
        if n:
            self.status_changed.emit(f"Remote: {n} client{'s' if n != 1 else ''}", "ok")
        else:
            self.status_changed.emit(f"Remote: listening on {self.port}", "neutral")

    def _on_new_connection(self) -> None:
        while self._server.hasPendingConnections():
            sock = self._server.nextPendingConnection()
            self._buffers[sock] = bytearray()
            sock.readyRead.connect(lambda s=sock: self._on_ready_read(s))
            sock.disconnected.connect(lambda s=sock: self._on_disconnected(s))
        self._emit_status()

    def _on_disconnected(self, sock: QTcpSocket) -> None:
        self._buffers.pop(sock, None)
        if self._pending is not None and self._pending[0] is sock:
            self._pending = None  # drop the reply; the move finishes normally
        try:
            sock.deleteLater()
            self._emit_status()
        except RuntimeError:
            pass  # Qt objects already torn down during shutdown

    def _on_ready_read(self, sock: QTcpSocket) -> None:
        buf = self._buffers.get(sock)
        if buf is None:
            return
        buf += bytes(sock.readAll())
        while True:
            idx = buf.find(b"\n")
            if idx < 0:
                break
            line = bytes(buf[:idx])
            del buf[: idx + 1]
            if line.strip():
                self._handle_line(sock, line)
            if sock not in self._buffers:
                return
        if len(buf) > _MAX_LINE_BYTES:
            sock.disconnectFromHost()

    # ---- replies ----

    def _send(self, sock: QTcpSocket, obj: dict[str, Any]) -> None:
        if sock not in self._buffers:
            return
        sock.write(json.dumps(obj, allow_nan=False).encode("utf-8") + b"\n")

    def _ok(self, sock: QTcpSocket, rid: Any, result: dict[str, Any]) -> None:
        self._send(sock, {"id": rid, "ok": True, "result": result})

    def _err(self, sock: QTcpSocket, rid: Any, code: str, message: str | None = None) -> None:
        self._send(
            sock,
            {"id": rid, "ok": False, "error": {"code": code, "message": message or _MESSAGES.get(code, code)}},
        )

    # ---- request dispatch ----

    def _handle_line(self, sock: QTcpSocket, line: bytes) -> None:
        try:
            req = json.loads(line.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            self._err(sock, None, "bad_request", "Malformed JSON.")
            return
        if not isinstance(req, dict):
            self._err(sock, None, "bad_request", "Request must be a JSON object.")
            return
        rid = req.get("id")
        method = req.get("method")
        params = req.get("params", {})
        if params is None:
            params = {}
        if not isinstance(method, str):
            self._err(sock, rid, "bad_request", "Missing method.")
            return
        if not isinstance(params, dict):
            self._err(sock, rid, "bad_request", "params must be an object.")
            return
        try:
            self._dispatch(sock, rid, method, params)
        except Exception as exc:  # never let a client request crash the GUI
            self._err(sock, rid, "failed", f"Internal error: {exc}")

    def _dispatch(self, sock: QTcpSocket, rid: Any, method: str, params: dict[str, Any]) -> None:
        if method == "ping":
            self._ok(sock, rid, {"app": "DAQ XY Control", "version": __version__, "protocol": PROTOCOL_VERSION})
        elif method == "get_state":
            self._ok(sock, rid, self._window.remote_state())
        elif method == "move_real":
            self._move_real(sock, rid, params)
        elif method == "stop":
            self._stop(sock, rid)
        else:
            self._err(sock, rid, "unknown_method", f"Unknown method: {method}")

    def _move_real(self, sock: QTcpSocket, rid: Any, params: dict[str, Any]) -> None:
        coords: list[float] = []
        for key in ("x", "y"):
            v = params.get(key)
            if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
                self._err(sock, rid, "bad_request", f"Parameter '{key}' must be a finite number.")
                return
            coords.append(float(v))
        if self._pending is not None:
            self._err(sock, rid, "busy")
            return
        # Register first: the window may report a failure synchronously.
        self._pending = (sock, rid)
        code = self._window.remote_move_real(coords[0], coords[1])
        if code is not None:
            self._pending = None
            self._err(sock, rid, code)

    def _stop(self, sock: QTcpSocket, rid: Any) -> None:
        pending, self._pending = self._pending, None
        if pending is not None:
            self._err(pending[0], pending[1], "cancelled", "The move was cancelled by a stop request.")
        stopped = bool(self._window.remote_stop())
        self._ok(sock, rid, {"stopped": stopped})

    # ---- window notifications ----

    def _on_reached(self) -> None:
        pending, self._pending = self._pending, None
        if pending is None:
            return
        st = self._window.remote_state()
        self._ok(pending[0], pending[1], {"target_real": st["target_real"], "measured_real": st["measured_real"]})

    def _on_aborted(self, code: str, message: str) -> None:
        pending, self._pending = self._pending, None
        if pending is not None:
            self._err(pending[0], pending[1], code, message)
