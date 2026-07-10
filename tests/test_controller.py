from __future__ import annotations

from enum import Enum, IntEnum

import pytest

from evi_supervisor.config import AppConfig, ChargepointConfig, LimitConfig
from evi_supervisor.controller import ControllerError, SupervisorController


class Req(Enum):
    SUP0_Idle = 0
    SUP1_Approbation = 1
    SUP2_Cancellation = 2
    SUP3_AllocationDone = 3
    SUP4_SECCSupervisorStopChargeReq = 4
    SUP5_Terminate = 5
    SUP6_Reset = 6


class State(IntEnum):
    CP1_WaitForSupApprob = 1
    CP8_ChargeLoop = 8
    CP14_ReleasePUs = 14
    CP17_EmergencyStop = 17
    CP18_Reset = 18


class FakeAllocation:
    raw = 1 << 14
    mode = "PARALLEL"
    mpu_list = []
    bmpu_list = [1]


class FakeSECC:
    def __init__(self) -> None:
        self.state = State.CP18_Reset
        self.substate = 0
        self.commands = []
        self.SUP_MaxDcChargePower = 0
        self.SUP_MaxDcChargeVoltage = 0
        self.SUP_MaxDcChargeCurrent = 0
        self.SUP_MaxAcChargeCurrent = 0
        self.puAllocationCurrent = None
        self.puAllocationTarget = None
        self.error = "OK"
        self.extended_error = 0
        self.measured_dc_voltage = 400.0
        self.measured_dc_current = 25.0
        self.SoC = 55
        self.charged_energy = 1000

    @property
    def SUP_RequestCode(self):
        return self.commands[-1] if self.commands else Req.SUP0_Idle

    @SUP_RequestCode.setter
    def SUP_RequestCode(self, value):
        self.commands.append(value)
        if value == Req.SUP2_Cancellation:
            self.state = State.CP17_EmergencyStop
        elif value == Req.SUP6_Reset:
            self.state = State.CP18_Reset
        elif value == Req.SUP0_Idle:
            self.state = State.CP1_WaitForSupApprob
        elif value == Req.SUP1_Approbation:
            self.substate = 31
        elif value == Req.SUP3_AllocationDone:
            self.state = State.CP8_ChargeLoop
        elif value == Req.SUP4_SECCSupervisorStopChargeReq:
            self.state = State.CP14_ReleasePUs

    def wait_for_state(self, state, timeout_s=10):
        assert self.state == state

    def wait_for_substate(self, substate, timeout_s=10):
        assert self.substate == substate


@pytest.fixture(autouse=True)
def patch_watt(monkeypatch):
    monkeypatch.setattr(
        "evi_supervisor.controller._watt_supervisor_enums",
        lambda: (Req, State),
    )
    monkeypatch.setattr(
        "evi_supervisor.controller._allocation_word",
        lambda mode, bmpus: FakeAllocation(),
    )


def make_controller() -> tuple[SupervisorController, FakeSECC]:
    secc = FakeSECC()
    config = AppConfig(
        chargepoint=ChargepointConfig(bmpu_list=(1,)),
        limits=LimitConfig(max_power_w=150_000, max_voltage_v=500, max_current_a=200),
    )
    return SupervisorController(config, secc=secc), secc


def test_start_session_applies_limits_and_reaches_charge_loop():
    controller, secc = make_controller()

    status = controller.start_session(50_000)

    assert status.session_active is True
    assert status.service_state == "charging"
    assert secc.SUP_MaxDcChargePower == 50_000
    assert secc.SUP_MaxDcChargeVoltage == 500
    assert secc.SUP_MaxDcChargeCurrent == 200
    assert secc.puAllocationCurrent is not None
    assert secc.puAllocationTarget is not None
    assert secc.commands == [
        Req.SUP6_Reset,
        Req.SUP0_Idle,
        Req.SUP1_Approbation,
        Req.SUP3_AllocationDone,
    ]


def test_start_session_cancels_when_not_reset():
    controller, secc = make_controller()
    secc.state = State.CP8_ChargeLoop

    controller.start_session(25_000)

    assert secc.commands[0] == Req.SUP2_Cancellation
    assert secc.commands[-1] == Req.SUP3_AllocationDone


def test_update_setpoint_requires_active_session():
    controller, _secc = make_controller()

    with pytest.raises(ControllerError, match="without an active"):
        controller.update_setpoint(10_000)


def test_update_setpoint_rejects_above_limit():
    controller, _secc = make_controller()

    with pytest.raises(ControllerError, match="<= 150000"):
        controller.start_session(150_001)


def test_stop_session_uses_ordered_stop_sequence():
    controller, secc = make_controller()
    controller.start_session(30_000)
    secc.commands.clear()

    status = controller.stop_session()

    assert status.session_active is False
    assert status.service_state == "ready"
    assert secc.commands == [
        Req.SUP4_SECCSupervisorStopChargeReq,
        Req.SUP5_Terminate,
    ]


def test_status_reports_measured_power():
    controller, _secc = make_controller()

    status = controller.status()

    assert status.measured_power_w == 10_000
    assert status.soc == 55
