# DAQ XY Qt Readback

PySide6 desktop UI for controlling NI-DAQ analog outputs (`AO0`/`AO1`) from an XY pad, sliders, and nudge buttons.

- Output transitions are ramped (no instant jumps).
- Includes `Center (X=5, Y=5)` and `Zero DAQ output` actions.
- Uses `iv_automation.DaqControl` with a real NI-DAQ device (no simulator fallback).
- Opens with the NI-DAQ disconnected; the Scanner panel has an explicit DAQ Connect/Disconnect control.
- Uses one bundled app icon for the Qt window and Windows taskbar identity.
- Uses a single-row header, a larger XY pad, and device-specific status and control panels.
- Optionally controls an ANC300 coarse XYZ positioner without affecting DAQ-only systems.
- Includes a compact, always-on-top directional controller for working beside PowerPoint or other applications.

## Run the app

### Install a released version

[Download DAQ XY Control 1.3.0 for Windows](https://github.com/ylylyl98/daq_xy_qt_readback_repo/releases/latest/download/DAQ-XY-Control-Setup-1.3.0.exe)

Run the downloaded installer. It includes Python, PySide6, and the application packages;
users do not need to install Python. Vendor hardware drivers, including NI-DAQmx,
remain separate prerequisites. The [GitHub Releases page](https://github.com/ylylyl98/daq_xy_qt_readback_repo/releases/latest)
also provides a portable ZIP and SHA-256 checksums.

The installed app checks for a newer stable GitHub Release in the background no more
than once per day. Update failures are silent and never affect hardware control. Use
**About → Check for updates** for a manual check. Updates are installed by closing the
app and running the newer installer; scanner and positioner settings are preserved.

### Run from source

```bat
git clone https://github.com/ylylyl98/daq_xy_qt_readback_repo.git
```

### Windows one-click launcher

Double-click `Start_DAQ_XY_UI.bat`.

It will:
1. Create or refresh a `DAQ XY Control (Source)` shortcut on the Desktop and in the Start menu, using the app icon.
2. Update the clone: fetch from GitHub and fast-forward `main`.
3. Create `.venv/` if missing.
4. Install dependencies when `requirements.txt` or `pyproject.toml` changed since the last install.
5. Launch the app.

The update step only ever fast-forwards. It is skipped, and the existing local version starts, when
there is no network, the branch is not `main`, tracked files have local changes, or `main` has
unpushed commits.

After the first run you can start the app from the `DAQ XY Control (Source)` shortcut instead of the
`.bat`; it does the same update-then-launch. To keep it on the taskbar, right-click the running app's
taskbar icon and choose "Pin to taskbar". Run `Start_DAQ_XY_UI.bat` again if you move the folder.

`Create_DAQ_XY_Desktop_Shortcut.bat` creates the same shortcuts without starting the app.

Optional arguments:

```bat
Start_DAQ_XY_UI.bat Dev1 ao0 ao1
```

### Manual run (from repo root)

```powershell
python -m venv .venv
.venv\Scripts\activate
python -m pip install -r requirements.txt
$env:PYTHONPATH="src"
python -m daq_xy_qt_readback --dev Dev1 --ao-x ao0 --ao-y ao1
```

### Editable install path

```powershell
python -m pip install -e .
daq-xy-ui --dev Dev1 --ao-x ao0 --ao-y ao1
```

## Minimal smoke check

From repo root:

```powershell
python scripts\smoke_check.py
python -m compileall .
```

## Build a Windows release

The reproducible packaging files are under `packaging/windows`. On Windows, install
the project and PyInstaller, then build the one-folder application:

```powershell
python -m pip install . pyinstaller
python scripts/build_windows.py
```

With Inno Setup 6 installed, build the installer too:

```powershell
python scripts/build_windows.py --installer
```

Detailed versioning, test, signing, and release instructions are in
[`docs/RELEASING.md`](docs/RELEASING.md). Pushing a matching version tag starts the
GitHub Actions Windows release workflow.

## Compact controller

Click **Compact** in the full window to switch to a small, always-on-top controller.
The **Scanner** tab controls only the NI-DAQ; the **Positioner** tab controls only
ANC300 coarse XYZ motion. Connect the DAQ in Scanner and select **Enable output**
to allow voltage changes. Enabling preserves the current voltage. Each direction
click keeps the existing ramped `0.05 V` real-space nudge behavior.

The compact Scanner page shows the current hardware X/Y output voltages in volts
to three decimal places. Uncertain readings are marked **cached**; disconnected
values are shown as dashes.

- Click the center restore button or press `Esc` to return to the full interface.
- When the compact window has keyboard focus, the arrow keys nudge in the matching direction.
- Switching views does not reconnect the DAQ or change the current output or target.
- **Zero DAQ output** ramps the scanner's hardware X/Y outputs to 0 V without changing
  ANC300 modes. It is available in both full and compact views.
- Closing with a connected DAQ asks **Ramp X/Y to 0 V and close?** Choose **Close**
  to ramp and verify zero before exiting, or **Cancel** (the default) to keep working.
  A failed or interrupted ramp keeps the app open. ANC300 modes are unchanged.
- Low-level connection cleanup does not command a voltage reset. A crash cannot
  execute the normal close sequence; retention of output voltage after a crash
  depends on the DAQ hardware and driver and must be verified on the instrument.

## Remote control

The app starts a small command server so another local program (for example a spectrometer app doing point-by-point mapping) can move the scanner and be told when it has settled. It listens on `127.0.0.1` only (loopback, never the network), default port `8765`; use `--remote-port <port>` to change it or `--remote-port 0` to disable it. If the port is busy the status bar shows "Remote: port N unavailable" and the app keeps running.

Remote moves use exactly the same path as manual moves (ramp, clamping, readback verification, the "Enable output" gate, fail-closed behaviour); the app remains the only owner of the DAQ. Out-of-range targets are rejected, not clamped.

Protocol: newline-delimited UTF-8 JSON, one object per line. Request `{"id": <any>, "method": "<name>", "params": {...}}`; success reply `{"id": ..., "ok": true, "result": {...}}`; error reply `{"id": ..., "ok": false, "error": {"code": "...", "message": "..."}}`.

| Method | Params | Result |
| --- | --- | --- |
| `ping` | none | `{"app", "version", "protocol": 1}` |
| `get_state` | none | `{"connected", "output_enabled", "moving", "target_real": [x, y] or null, "measured_real": [x, y] or null, "readback_uncertain", "v_min", "v_max", "unit": "V"}` |
| `move_real` | `{"x": float, "y": float}` (real-space volts) | Replied only once the move has finished and the app's at-target check passed: `{"target_real": [x, y], "measured_real": [x, y]}` |
| `stop` | none | Cancels the pending `move_real` and stops the ramp where it is: `{"stopped": true or false}` |

Error codes: `bad_request`, `unknown_method`, `not_connected`, `output_disabled`, `out_of_range`, `busy` (another remote `move_real` pending, or the DAQ is grounding), `superseded` (target changed locally while pending), `failed` (ramp aborted or verification failed; the reason is in `message`), `cancelled`.

## Expected folder structure

```text
daq_xy_qt_readback_repo/
  Create_DAQ_XY_Desktop_Shortcut.bat
  Start_DAQ_XY_UI.bat
  src/daq_xy_qt_readback/
    assets/
      daq_xy_control_unique.ico
      daq_xy_control_unique.svg
      daq_xy_icon.ico
      daq_xy_icon.svg
    __main__.py
    anc300_positioner.py
    daq_xy_qt_readback.py
    update_checker.py
    _version.py
  packaging/windows/
    daq_xy_control.spec
    daq_xy_control.iss
  scripts/
    smoke_check.py
  requirements.txt
  pyproject.toml
```

## Hardware wrapper (`iv_automation`)

For real hardware I/O, `iv_automation.py` must be importable in the same environment.
If unavailable, app startup fails with a clear error.

## Optional ANC300 positioner

Positioner support is disabled by default and never opens a serial port automatically.
In the **Setup** tab, enable the positioner for the current PC, select its COM port,
assign unique ANC300 axes to X/Y/Z, and state which physical direction corresponds
to each axis's positive command. Apply saves these settings in the current Windows
user's application-data folder. Use the **Positioner** tab to connect explicitly and
move using physical direction labels.

The DAQ and ANC300 connections are independent. Connecting or disconnecting either
device does not connect, disconnect, or change the outputs of the other device.
Scanner enable, zero, and stop commands never send ANC300 commands. Positioner
enable, ground, and motion commands never change the DAQ outputs.

Applying positioner settings sends no movement command. DAQ scanner operation remains
available when the positioner is disabled, absent, or disconnected.

After connecting, use **GROUND POSITIONER** in the **Positioner** tab to send the ANC300
`setm <axis> gnd` command to all configured axes. This disables their outputs and
connects them to chassis ground. Use **ENABLE POSITIONER** to explicitly return the
configured positioner axes to stepping mode before issuing movement commands.

ANC300 is used only for the coarse positioner. Configure its X/Y/Z axes in Setup;
all distinct axes from 1 through 7 are available. No axes are reserved for the DAQ
scanner. Old settings files retain their positioner mapping and directions; obsolete
ANC300 scanner-axis fields are ignored.

**Zero DAQ output** needs only the DAQ connection and targets hardware X/Y 0 V regardless
of coordinate mapping. It replaces any active movement target, blocks competing
movement while ramping, and holds at zero after completion. **Stop Ramp** interrupts
the ramp at its current output.

In both layouts, **Center (X=5, Y=5)** sits between the DAQ direction buttons and
returns to the real-space center. **Stop Ramp** is directly below the direction pad.
The full Scanner page has an **Enable DAQ output control** checkbox, and Compact has
an **Enable/Disable output** button beside **Zero output**. Disabling stops voltage
changes at the current output; use the zero button to ramp to zero. Zeroing blocks competing movement,
sends an exact 0 V target, and verifies three consecutive readbacks within ±0.010 V.
Uncertain readback or a failed verification stops the operation and keeps a pending
close from completing. These checks do not depend on ANC300 settings or connection.

Hardware readback retains the measured voltage, including negative values; it is
never clipped to zero for verification. Non-finite readings are marked uncertain.
Readback outside the 0–10 V control range by more than 0.010 V blocks further ramp
writes, so an out-of-range starting voltage cannot cause a sudden correction.

Ramps advance from the last commanded voltage, independently of measurement noise.
After sending the exact target, the app only reads back: ordinary moves finish
within ±0.010 V, while zeroing requires three consecutive samples in that range.
Verification stops after 30 unsuccessful polls. Zeroing also checks for meaningful
progress, and every ramp has a travel-based time limit with settling and scheduling
allowance. A failed check stops output control and leaves a pending close open.

Positioner motion requires an explicit **Enable Positioner** action. Grounding sends
STOP before switching each configured positioner axis to GND; movement never silently
re-enables a grounded positioner axis.

Both layouts offer **Step** and **Continuous** modes. Step sends the selected count
(X/Y: 1–1000; Z: 1–100). Continuous repeats single-step commands (`stepu <axis> 1`
or `stepd <axis> 1`) while a direction button is held. Release cancels further steps
and requests STOP. The selected step count is used only in Step mode.
Each single step waits for the controller's `stepw <axis>` completion acknowledgment.
In Step mode with count 1, the buttons become available as soon as that reply arrives,
without an added 250 ms guard or automatic STOP commands. Continuous starts the next
single step after that reply, yielding to queued release/STOP requests between steps.
The repeat rate depends on the controller's step frequency and serial round trips.
The controller's frequency and amplitude settings are not changed.
Changing modes, hiding the held button, losing window focus, or closing the window
requests STOP. Other directions are locked while moving; STOP remains available.
Compact arrow-key shortcuts apply only in Step mode; Continuous uses the held buttons.

Moves with more than one step stay busy for the interval estimated from step count / queried frequency
plus 250 ms, then send STOP and wait for acknowledgment before accepting another move.
This is a conservative timing guard. Neither timing nor `stepw` provides position
feedback or an arrival measurement. The blocking `stepw` command is used only for
single steps; longer moves keep the timer so STOP can interrupt them.
Do not change the controller frequency externally during a move. Explicit busy/moving
rejections are stopped and shown in the status text without disconnecting after STOP
succeeds. Other command/communication failures remain errors. Stop requests are handled
after any serial exchange already in progress; a lost connection cannot guarantee a
hardware stop. An unconfirmed STOP is remembered even after the repeat timer is
cancelled; disconnect and shutdown retry it. If the serial connection was lost,
restore the original COM port, baud rate, and axis mapping so STOP can be confirmed
before changing connections or starting another move. These controls must be verified
on the connected instrument before use.

## Troubleshooting

- `No module named daq_xy_qt_readback`: set `PYTHONPATH=src` (manual mode) or use `pip install -e .`.
- `No module named PySide6`: run `python -m pip install -r requirements.txt`.
- `Real DAQ control is unavailable`: install/import `iv_automation.py` dependencies (`nidaqmx`, `pyvisa`, `numpy`) in the same environment.
- Window fails to open with DAQ errors: verify device/channel names (`--dev`, `--ao-x`, `--ao-y`) and NI-DAQ availability.
- If GUI launch works but hardware writes do not: confirm `iv_automation.DaqControl` methods are available in your environment.
