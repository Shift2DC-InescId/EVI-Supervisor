from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

try:
    import tomllib
except ModuleNotFoundError:  # pragma: no cover - Python < 3.11
    import tomli as tomllib  # type: ignore[no-redef]


@dataclass(frozen=True)
class CanConfig:
    enabled: bool = True
    interface: str = "socketcan"
    channel: str = "can0"
    bitrate: int = 500_000
    supervisor_node_id: int = 0x02
    heartbeat_ms: int = 1000


@dataclass(frozen=True)
class ChargepointConfig:
    type: str = "EVIS_A_CCS"
    interface: str = "EXTENDED"
    power_unit_node_id: int = 96
    bmpu_list: tuple[int, ...] = (1,)
    allocation_mode: str = "parallel"


@dataclass(frozen=True)
class LimitConfig:
    max_power_w: int = 150_000
    max_voltage_v: int = 500
    max_current_a: int = 200
    max_ac_current_a: int = 100
    min_power_w: int = 0


@dataclass(frozen=True)
class WebConfig:
    host: str = "0.0.0.0"
    port: int = 8081
    username: str = "admin"
    password: str = "admin"
    session_secret: str = "change-me-before-deployment"
    session_max_age_seconds: int = 28_800


@dataclass(frozen=True)
class AppConfig:
    can: CanConfig = CanConfig()
    chargepoint: ChargepointConfig = ChargepointConfig()
    limits: LimitConfig = LimitConfig()
    web: WebConfig = WebConfig()


def _section(data: dict[str, Any], name: str) -> dict[str, Any]:
    value = data.get(name, {})
    if not isinstance(value, dict):
        raise ValueError(f"Configuration section [{name}] must be a table")
    return value


def load_config(path: str | Path | None = None) -> AppConfig:
    if path is None:
        return AppConfig()

    config_path = Path(path)
    if not config_path.exists():
        raise FileNotFoundError(f"Configuration file not found: {config_path}")

    with config_path.open("rb") as handle:
        raw = tomllib.load(handle)

    can = CanConfig(**_section(raw, "can"))
    charge_raw = _section(raw, "chargepoint")
    if "bmpu_list" in charge_raw:
        charge_raw = {**charge_raw, "bmpu_list": tuple(charge_raw["bmpu_list"])}
    chargepoint = ChargepointConfig(**charge_raw)
    limits = LimitConfig(**_section(raw, "limits"))
    web = WebConfig(**_section(raw, "web"))
    return AppConfig(can=can, chargepoint=chargepoint, limits=limits, web=web)
