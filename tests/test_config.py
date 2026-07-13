from __future__ import annotations

from pathlib import Path

from evi_supervisor.config import load_config


def test_load_config_from_toml(tmp_path: Path):
    path = tmp_path / "config.toml"
    path.write_text(
        """
[can]
enabled = false
interface = "socketcan"
channel = "can1"
bitrate = 250000

[chargepoint]
power_unit_node_id = 96
bmpu_list = [1, 2]

[limits]
max_power_w = 42000

[web]
username = "operator"
password = "secret"
session_secret = "test-secret"
""",
        encoding="utf-8",
    )

    config = load_config(path)

    assert config.can.enabled is False
    assert config.can.channel == "can1"
    assert config.can.bitrate == 250000
    assert config.chargepoint.power_unit_node_id == 96
    assert config.chargepoint.bmpu_list == (1, 2)
    assert config.limits.max_power_w == 42000
    assert config.web.username == "operator"


def test_default_config_uses_requested_can_and_web_values():
    config = load_config()

    assert config.can.enabled is True
    assert config.can.channel == "can0"
    assert config.can.bitrate == 500000
    assert config.chargepoint.power_unit_node_id == 96
    assert config.chargepoint.bmpu_list == (1,)
    assert config.web.port == 8081
    assert config.web.username == "admin"
    assert config.web.password == "admin"
