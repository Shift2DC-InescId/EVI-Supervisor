# Checklist To Connect EVI To A Car With This Supervisor

Use this supervisor only after validating CAN, power unit behavior, safety interlocks, limits, and the EVI state machine on bench.

Current expected configuration:

- charge point: `EVIS_A_CCS`
- CAN interface: `can0`
- CAN bitrate: `500000`
- web port: `8081`
- physical power unit node: `96` as `BMPU_ID_96`
- EVI allocation: `bmpu_list = [1]`

## Hardware Steps

- Verify the EVI, DCDC/power unit, EV connector, contactors, precharge circuit, insulation monitoring, emergency stop, and protective earth are wired according to the EVI and converter documentation.
- Confirm CAN wiring:
  - `CAN_H`, `CAN_L`, and GND reference are connected as required by the devices.
  - 120 ohm termination is present at both ends of the CAN bus.
  - The EVI Linux CAN interface is `can0`.
  - The bus bitrate is `500000`.
- Confirm power unit identity:
  - physical power unit node is `96`, matching `BMPU_ID_96` in the DBC.
  - do not set `bmpu_list = [96]`; keep `bmpu_list = [1]` because it is an EVI allocation index, not a CAN node ID.
- Confirm safety inputs before connecting a real car:
  - emergency stop opens the power path.
  - contactors open by default.
  - insulation monitoring is active.
  - `disable_securities()` is not used in real operation.
  - voltage, current, and power limits are conservative.
- Bench test first with no vehicle HV present, then with a dummy load or simulator if available, then with the car.

## Software Steps

- On the EVI Linux target:
  - install the repository and dependencies.
  - create `config.toml` from `config.example.toml`.
  - keep `[can] enabled = true`.
  - confirm `channel = "can0"`, `bitrate = 500000`, `power_unit_node_id = 96`, and `bmpu_list = [1]`.
- Bring up CAN before running the supervisor:

```bash
ip link set can0 type can bitrate 500000
ip link set can0 up
ip -details link show can0
```

- Start the supervisor:

```bash
EVI_SUPERVISOR_CONFIG=config.toml evi-supervisor
```

- Open the web UI:
  - `http://<evi-ip>:8081/`
  - login with `admin/admin`, then change credentials before regular use.

## Commissioning Sequence

- With no car connected:
  - verify the UI opens.
  - verify CAN status is not `can_disabled`.
  - check logs for CANopen/EVI errors.
- With EVI and power unit powered but no HV output enabled:
  - verify EVI heartbeat.
  - verify the supervisor sees `EVIS_A_CCS`.
  - verify no emergency or fault state is active.
- With car connected:
  - start with a very low power setpoint.
  - confirm cable lock, pilot, and state progression.
  - confirm the EVI reaches charge loop state `CP8_ChargeLoop`.
  - confirm measured voltage and current are plausible.
  - test Stop.
  - test Emergency Stop.
- Increase setpoint only after stable low-power operation.

## Test Plan

- Software:
  - `python -m compileall src tests`
  - `pytest` once test dependencies are installed.
- CAN:
  - use `candump can0` to verify traffic.
  - verify node `96` frames appear as expected.
- UI:
  - `GET /api/status` works after login.
  - Start rejects unsafe setpoints.
  - Stop transitions cleanly.
- Hardware:
  - emergency stop physically removes power.
  - contactors open on stop/fault.
  - insulation fault is detected before charging.

## Assumptions

- First vehicle interface is CCS on `EVIS_A_CCS`.
- The physical converter/power unit at node `96` speaks the expected EVI/BMPU protocol.
- The EVI library internally uses `EVIS_A_NODE_ID = 0x10` and `PM_CCS_A = 0x11`.
- Final power, voltage, and current limits must be confirmed from the real DCDC, cable, connector, and vehicle ratings before charging.
