# EVI Supervisor

Web supervisor for `EVIS_A_CCS` using the Watt & Well `watt_node_v2` CANopen library.

## Install

On the EVI Linux target, from this repository:

```bash
python -m venv .venv
. .venv/bin/activate
pip install -r requirements.txt
pip install -e . --no-deps
cp config.example.toml config.toml
```

Edit `config.toml` before connecting to real hardware: limits, credentials and any site-specific power unit mapping.

Before connecting to a real vehicle, follow the commissioning checklist in [docs/connect-evi-to-car-checklist.md](docs/connect-evi-to-car-checklist.md).

## Run

```bash
EVI_SUPERVISOR_CONFIG=config.toml evi-supervisor
```

The UI is served on `http://<evi-ip>:8081/` by default.

Alternatively, without installing the console script:

```bash
PYTHONPATH=src EVI_SUPERVISOR_CONFIG=config.toml python -m evi_supervisor.app
```

For local UI checks on Windows or any machine without `socketcan/can0`, run without CAN:

```powershell
$env:EVI_SUPERVISOR_SKIP_CAN="1"
.venv\Scripts\python.exe -m uvicorn evi_supervisor.app:app --host 127.0.0.1 --port 8081
```

In this mode the UI opens and reports `can_disabled`; start/stop commands still require real CAN.

## Hardware Behavior

The first version controls `EVIS_A_CCS` in `EXTENDED` supervisor mode on `can0` at `500000` bit/s. The `watt_node_v2` library resolves the EVI node for `EVIS_A_CCS` internally as `EVIS_A_NODE_ID = 0x10`, with `PM_CCS_A = 0x11`.

Set `[can] enabled = false` only for local UI/demo runs. Keep it `true` on the EVI Linux target.

The physical power unit node provided for this installation is `96`, represented in the DBC as `BMPU_ID_96`. This is not the same value as `bmpu_list`: `AllocationWord.bmpu_list` uses EVI allocation indexes, so the default stays `bmpu_list = [1]`.

The web power setpoint is applied as `SUP_MaxDcChargePower`; the EVI/BMPU stack is expected to translate the charge session and power unit setpoints according to the provided DBC and firmware behavior.

`disable_securities()` is intentionally not used.

## Tests

```bash
pip install -e ".[test]"
pytest
```
