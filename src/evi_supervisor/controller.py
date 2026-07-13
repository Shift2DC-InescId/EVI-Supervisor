from __future__ import annotations

import logging
import threading
from dataclasses import asdict, dataclass
from enum import Enum
from typing import Any, Protocol

from .config import AppConfig

logger = logging.getLogger(__name__)


class ControllerError(RuntimeError):
    """Raised when the supervisor cannot safely execute an operator command."""


@dataclass
class SupervisorStatus:
    connected: bool
    session_active: bool
    power_setpoint_w: int
    max_voltage_v: int
    max_current_a: int
    cp_state: str | int | None = None
    cp_substate: str | int | None = None
    error: str | None = None
    extended_error: str | int | None = None
    measured_dc_voltage_v: float | None = None
    measured_dc_current_a: float | None = None
    measured_power_w: float | None = None
    soc: int | None = None
    charged_energy: float | None = None
    allocation_current: dict[str, Any] | None = None
    allocation_target: dict[str, Any] | None = None
    service_state: str = "stopped"
    last_error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class SECCLike(Protocol):
    SUP_MaxDcChargePower: int
    SUP_MaxDcChargeVoltage: int
    SUP_MaxDcChargeCurrent: int
    SUP_MaxAcChargeCurrent: int
    SUP_RequestCode: Any
    puAllocationCurrent: Any
    puAllocationTarget: Any
    state: Any
    substate: int

    def wait_for_state(self, state: Any, timeout_s: int = 10) -> None: ...

    def wait_for_substate(self, substate: int, timeout_s: int = 10) -> None: ...


class SupervisorController:
    def __init__(self, config: AppConfig, secc: SECCLike | None = None) -> None:
        self.config = config
        self._secc = secc
        self._network: Any = None
        self._supervisor: Any = None
        self._lock = threading.RLock()
        self._session_active = False
        self._power_setpoint_w = 0
        self._last_error: str | None = (
            "CAN disabled by configuration" if not config.can.enabled and secc is None else None
        )
        self._service_state = (
            "ready"
            if secc is not None
            else "can_disabled"
            if not config.can.enabled
            else "stopped"
        )

    @property
    def connected(self) -> bool:
        return self._secc is not None

    def connect(self) -> None:
        with self._lock:
            if self._secc is not None:
                return
            if not self.config.can.enabled:
                self.disable_can("CAN disabled by configuration")
                return
            try:
                self._connect_hardware()
                self._service_state = "ready"
                self._last_error = None
            except Exception as exc:
                self._service_state = "fault"
                self._last_error = str(exc)
                raise

    def disable_can(self, reason: str = "CAN disabled") -> None:
        with self._lock:
            self._network = None
            self._supervisor = None
            self._secc = None
            self._session_active = False
            self._service_state = "can_disabled"
            self._last_error = reason

    def _connect_hardware(self) -> None:
        import canopen
        from watt_node_v2.node.supervisor import (
            ChargePointType,
            GlobalSupervisor,
            SupervisorInterface,
        )

        cp_type = ChargePointType[self.config.chargepoint.type]
        interface = SupervisorInterface[self.config.chargepoint.interface]

        network = canopen.Network()
        network.connect(
            interface=self.config.can.interface,
            channel=self.config.can.channel,
            bitrate=self.config.can.bitrate,
        )

        supervisor = GlobalSupervisor(
            network=network,
            chargepoints=[cp_type],
            interface=interface,
            node_id=self.config.can.supervisor_node_id,
        )
        supervisor.start()
        supervisor.node.nmt.start_heartbeat(self.config.can.heartbeat_ms)

        self._network = network
        self._supervisor = supervisor
        self._secc = supervisor.SECCSupervisors[cp_type]

    def disconnect(self) -> None:
        with self._lock:
            if self._network is not None:
                self._network.disconnect()
            self._network = None
            self._supervisor = None
            self._secc = None
            self._session_active = False
            self._service_state = "stopped"

    def start_session(self, power_w: int) -> SupervisorStatus:
        with self._lock:
            self._require_secc()
            self._validate_power(power_w)
            self._service_state = "starting"
            self._last_error = None
            try:
                self._apply_limits(power_w)
                self._run_start_sequence()
                self._power_setpoint_w = power_w
                self._session_active = True
                self._service_state = "charging"
            except Exception as exc:
                self._service_state = "fault"
                self._last_error = str(exc)
                raise ControllerError(f"Failed to start charge: {exc}") from exc
            return self.status()

    def update_setpoint(self, power_w: int) -> SupervisorStatus:
        with self._lock:
            self._require_secc()
            self._validate_power(power_w)
            if not self._session_active:
                raise ControllerError("Cannot update setpoint without an active charging session")
            self._apply_limits(power_w)
            self._power_setpoint_w = power_w
            return self.status()

    def stop_session(self) -> SupervisorStatus:
        with self._lock:
            secc = self._require_secc()
            self._service_state = "stopping"
            try:
                req, state = _watt_supervisor_enums()
                secc.SUP_RequestCode = req.SUP4_SECCSupervisorStopChargeReq
                secc.wait_for_state(state.CP14_ReleasePUs, timeout_s=10)
                secc.SUP_RequestCode = req.SUP5_Terminate
                self._session_active = False
                self._power_setpoint_w = 0
                self._service_state = "ready"
                self._last_error = None
            except Exception as exc:
                self._service_state = "fault"
                self._last_error = str(exc)
                raise ControllerError(f"Failed to stop charge: {exc}") from exc
            return self.status()

    def emergency_stop(self) -> SupervisorStatus:
        with self._lock:
            secc = self._require_secc()
            try:
                req, _state = _watt_supervisor_enums()
                secc.SUP_MaxDcChargePower = 0
                secc.SUP_RequestCode = req.SUP2_Cancellation
                self._session_active = False
                self._power_setpoint_w = 0
                self._service_state = "emergency_stop"
                self._last_error = None
            except Exception as exc:
                self._service_state = "fault"
                self._last_error = str(exc)
                raise ControllerError(f"Failed to request emergency stop: {exc}") from exc
            return self.status()

    def status(self) -> SupervisorStatus:
        with self._lock:
            secc = self._secc
            status = SupervisorStatus(
                connected=secc is not None,
                session_active=self._session_active,
                power_setpoint_w=self._power_setpoint_w,
                max_voltage_v=self.config.limits.max_voltage_v,
                max_current_a=self.config.limits.max_current_a,
                service_state=self._service_state,
                last_error=self._last_error,
            )
            if secc is None:
                return status

            status.cp_state = _enum_value(_safe_get(lambda: secc.state))
            status.cp_substate = _safe_get(lambda: secc.substate)
            status.error = _safe_get(lambda: secc.error)
            status.extended_error = _safe_get(lambda: secc.extended_error)
            status.measured_dc_voltage_v = _safe_get(lambda: secc.measured_dc_voltage)
            status.measured_dc_current_a = _safe_get(lambda: secc.measured_dc_current)
            status.soc = _safe_get(lambda: secc.SoC)
            status.charged_energy = _safe_get(lambda: secc.charged_energy)
            status.allocation_current = _allocation_to_dict(_safe_get(lambda: secc.puAllocationCurrent))
            status.allocation_target = _allocation_to_dict(_safe_get(lambda: secc.puAllocationTarget))
            if status.measured_dc_voltage_v is not None and status.measured_dc_current_a is not None:
                status.measured_power_w = status.measured_dc_voltage_v * status.measured_dc_current_a
            return status

    def _apply_limits(self, power_w: int) -> None:
        secc = self._require_secc()
        secc.SUP_MaxDcChargePower = power_w
        secc.SUP_MaxDcChargeVoltage = self.config.limits.max_voltage_v
        secc.SUP_MaxDcChargeCurrent = self.config.limits.max_current_a
        secc.SUP_MaxAcChargeCurrent = self.config.limits.max_ac_current_a

    def _run_start_sequence(self) -> None:
        secc = self._require_secc()
        req, state = _watt_supervisor_enums()
        allocation = _allocation_word(
            self.config.chargepoint.allocation_mode,
            self.config.chargepoint.bmpu_list,
        )

        logger.info("Current chargepoint state before start: %s", secc.state)
        if secc.state != state.CP18_Reset:
            secc.SUP_RequestCode = req.SUP2_Cancellation
            secc.wait_for_state(state.CP17_EmergencyStop, timeout_s=10)

        secc.SUP_RequestCode = req.SUP6_Reset
        secc.wait_for_state(state.CP18_Reset, timeout_s=10)

        secc.SUP_RequestCode = req.SUP0_Idle
        secc.wait_for_state(state.CP1_WaitForSupApprob, timeout_s=10)

        secc.SUP_RequestCode = req.SUP1_Approbation
        secc.puAllocationCurrent = allocation
        secc.puAllocationTarget = allocation
        secc.wait_for_substate(31, timeout_s=30)

        secc.SUP_RequestCode = req.SUP3_AllocationDone
        secc.wait_for_state(state.CP8_ChargeLoop, timeout_s=20)

    def _validate_power(self, power_w: int) -> None:
        if not isinstance(power_w, int):
            raise ControllerError("power_w must be an integer number of watts")
        if power_w < self.config.limits.min_power_w:
            raise ControllerError(f"power_w must be >= {self.config.limits.min_power_w}")
        if power_w > self.config.limits.max_power_w:
            raise ControllerError(f"power_w must be <= {self.config.limits.max_power_w}")

    def _require_secc(self) -> SECCLike:
        if self._secc is None:
            raise ControllerError("Supervisor is not connected to CAN")
        return self._secc


def _watt_supervisor_enums() -> tuple[type[Enum], type[Enum]]:
    from watt_node_v2.node.supervisor.supervisor import SECCSupervisorState, SupervisorRequestCode

    return SupervisorRequestCode, SECCSupervisorState


def _allocation_word(mode_name: str, bmpu_list: tuple[int, ...]):
    from watt_node_v2.node.supervisor import AllocationMode, AllocationWord

    allocation = AllocationWord()
    if mode_name.lower() == "parallel":
        allocation.mode = AllocationMode.PARALLEL
    elif mode_name.lower() == "series":
        allocation.mode = AllocationMode.SERIES
    else:
        raise ControllerError(f"Unsupported allocation mode: {mode_name}")
    allocation.bmpu_list = list(bmpu_list)
    return allocation


def _safe_get(getter):
    try:
        return getter()
    except Exception:
        return None


def _enum_value(value: Any) -> str | int | None:
    if value is None:
        return None
    if hasattr(value, "name"):
        return value.name
    if hasattr(value, "value"):
        return value.value
    return value


def _allocation_to_dict(allocation: Any) -> dict[str, Any] | None:
    if allocation is None:
        return None
    return {
        "raw": getattr(allocation, "raw", None),
        "mode": _enum_value(getattr(allocation, "mode", None)),
        "mpu_list": list(getattr(allocation, "mpu_list", []) or []),
        "bmpu_list": list(getattr(allocation, "bmpu_list", []) or []),
    }
