from __future__ import annotations

import hashlib
import hmac
import logging
import os
import time
from typing import Annotated

import uvicorn
from fastapi import Cookie, Depends, FastAPI, Form, HTTPException, Request, Response
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from pydantic import BaseModel

from .config import AppConfig, load_config
from .controller import ControllerError, SupervisorController

logger = logging.getLogger(__name__)


class PowerRequest(BaseModel):
    power_w: int


def create_app(config: AppConfig | None = None, controller: SupervisorController | None = None) -> FastAPI:
    cfg = config or load_config(os.getenv("EVI_SUPERVISOR_CONFIG"))
    ctrl = controller or SupervisorController(cfg)
    app = FastAPI(title="EVI Supervisor", version="0.1.0")
    app.state.config = cfg
    app.state.controller = ctrl

    @app.on_event("startup")
    def startup() -> None:
        if controller is None:
            if _skip_can(cfg):
                ctrl.disable_can("CAN disabled for local UI/demo mode")
                return
            try:
                ctrl.connect()
            except Exception:
                logger.exception("CAN supervisor startup failed")

    @app.on_event("shutdown")
    def shutdown() -> None:
        if controller is None:
            ctrl.disconnect()

    def require_login(session: Annotated[str | None, Cookie(alias="evi_session")] = None) -> None:
        if not _valid_session(cfg, session):
            raise HTTPException(status_code=401, detail="Authentication required")

    @app.get("/", response_class=HTMLResponse)
    def index(session: Annotated[str | None, Cookie(alias="evi_session")] = None) -> HTMLResponse:
        logged_in = _valid_session(cfg, session)
        return HTMLResponse(_page(logged_in, cfg))

    @app.post("/login")
    def login(username: Annotated[str, Form()], password: Annotated[str, Form()]) -> Response:
        if not hmac.compare_digest(username, cfg.web.username) or not hmac.compare_digest(
            password, cfg.web.password
        ):
            return HTMLResponse(_page(False, cfg, "Invalid credentials"), status_code=401)
        response = RedirectResponse("/", status_code=303)
        response.set_cookie(
            "evi_session",
            _make_session(cfg),
            max_age=cfg.web.session_max_age_seconds,
            httponly=True,
            samesite="strict",
        )
        return response

    @app.post("/logout")
    def logout() -> Response:
        response = RedirectResponse("/", status_code=303)
        response.delete_cookie("evi_session")
        return response

    @app.get("/api/status")
    def api_status(_auth: Annotated[None, Depends(require_login)]) -> dict:
        return ctrl.status().to_dict()

    @app.post("/api/session/start")
    def start_session(
        payload: PowerRequest, _auth: Annotated[None, Depends(require_login)]
    ) -> dict:
        return _json_status(lambda: ctrl.start_session(payload.power_w))

    @app.post("/api/session/stop")
    def stop_session(_auth: Annotated[None, Depends(require_login)]) -> dict:
        return _json_status(ctrl.stop_session)

    @app.post("/api/session/emergency-stop")
    def emergency_stop(_auth: Annotated[None, Depends(require_login)]) -> dict:
        return _json_status(ctrl.emergency_stop)

    @app.post("/api/setpoint")
    def setpoint(payload: PowerRequest, _auth: Annotated[None, Depends(require_login)]) -> dict:
        return _json_status(lambda: ctrl.update_setpoint(payload.power_w))

    @app.exception_handler(ControllerError)
    def controller_error(_request: Request, exc: ControllerError) -> JSONResponse:
        return JSONResponse({"detail": str(exc)}, status_code=400)

    return app


def _json_status(action) -> dict:
    try:
        return action().to_dict()
    except ControllerError:
        raise
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


def _skip_can(config: AppConfig) -> bool:
    value = os.getenv("EVI_SUPERVISOR_SKIP_CAN", "")
    env_skip = value.lower() in {"1", "true", "yes", "on"}
    return env_skip or not config.can.enabled


def _make_session(config: AppConfig) -> str:
    issued = str(int(time.time()))
    sig = hmac.new(
        config.web.session_secret.encode("utf-8"),
        issued.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()
    return f"{issued}.{sig}"


def _valid_session(config: AppConfig, cookie: str | None) -> bool:
    if not cookie or "." not in cookie:
        return False
    issued, sig = cookie.split(".", 1)
    if not issued.isdigit():
        return False
    if int(time.time()) - int(issued) > config.web.session_max_age_seconds:
        return False
    expected = hmac.new(
        config.web.session_secret.encode("utf-8"),
        issued.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()
    return hmac.compare_digest(sig, expected)


def _page(logged_in: bool, config: AppConfig, error: str | None = None) -> str:
    if not logged_in:
        error_html = f"<p class='error'>{error}</p>" if error else ""
        return f"""<!doctype html>
<html lang="en">
<head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>EVI Supervisor Login</title>{_style()}</head>
<body><main class="login"><h1>EVI Supervisor</h1>{error_html}
<form method="post" action="/login">
<label>Username<input name="username" autocomplete="username"></label>
<label>Password<input name="password" type="password" autocomplete="current-password"></label>
<button type="submit">Login</button>
</form></main></body></html>"""

    return f"""<!doctype html>
<html lang="en">
<head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>EVI Supervisor</title>{_style()}</head>
<body>
<header><h1>EVI Supervisor</h1><form method="post" action="/logout"><button>Logout</button></form></header>
<main>
<section class="controls">
<label>Power setpoint W<input id="power" type="number" min="{config.limits.min_power_w}" max="{config.limits.max_power_w}" step="1000" value="10000"></label>
<button id="start">Start</button><button id="setpoint">Apply Setpoint</button><button id="stop">Stop</button><button id="estop">Emergency Stop</button>
</section>
<section class="grid">
<article><span>Service</span><strong id="service_state">-</strong></article>
<article><span>Connected</span><strong id="connected">-</strong></article>
<article><span>Session</span><strong id="session_active">-</strong></article>
<article><span>CP State</span><strong id="cp_state">-</strong></article>
<article><span>Substate</span><strong id="cp_substate">-</strong></article>
<article><span>Setpoint</span><strong id="power_setpoint_w">-</strong></article>
<article><span>Voltage</span><strong id="measured_dc_voltage_v">-</strong></article>
<article><span>Current</span><strong id="measured_dc_current_a">-</strong></article>
<article><span>Power</span><strong id="measured_power_w">-</strong></article>
<article><span>SoC</span><strong id="soc">-</strong></article>
<article><span>Energy</span><strong id="charged_energy">-</strong></article>
<article><span>Error</span><strong id="error">-</strong></article>
</section>
<pre id="raw"></pre>
</main>
<script>
async function api(path, body) {{
  const opt = body ? {{method:'POST', headers:{{'Content-Type':'application/json'}}, body:JSON.stringify(body)}} : {{}};
  const res = await fetch(path, opt);
  const data = await res.json();
  if (!res.ok) throw new Error(data.detail || res.statusText);
  render(data);
}}
function val(id, value, suffix='') {{ document.getElementById(id).textContent = value === null || value === undefined ? '-' : value + suffix; }}
function render(s) {{
  val('service_state', s.service_state); val('connected', s.connected); val('session_active', s.session_active);
  val('cp_state', s.cp_state); val('cp_substate', s.cp_substate); val('power_setpoint_w', s.power_setpoint_w, ' W');
  val('measured_dc_voltage_v', s.measured_dc_voltage_v, ' V'); val('measured_dc_current_a', s.measured_dc_current_a, ' A');
  val('measured_power_w', s.measured_power_w, ' W'); val('soc', s.soc, ' %'); val('charged_energy', s.charged_energy);
  val('error', s.last_error || s.error || s.extended_error);
  document.getElementById('raw').textContent = JSON.stringify(s, null, 2);
}}
function power() {{ return {{power_w: Number(document.getElementById('power').value)}}; }}
document.getElementById('start').onclick = () => api('/api/session/start', power()).catch(alert);
document.getElementById('setpoint').onclick = () => api('/api/setpoint', power()).catch(alert);
document.getElementById('stop').onclick = () => api('/api/session/stop', {{}}).catch(alert);
document.getElementById('estop').onclick = () => api('/api/session/emergency-stop', {{}}).catch(alert);
setInterval(() => api('/api/status').catch(console.error), 1000);
api('/api/status').catch(console.error);
</script>
</body></html>"""


def _style() -> str:
    return """<style>
body{margin:0;font-family:Arial,sans-serif;background:#f5f7f8;color:#172126}header{height:56px;display:flex;align-items:center;justify-content:space-between;padding:0 24px;background:#13232b;color:#fff}h1{font-size:20px;margin:0}main{max-width:1120px;margin:24px auto;padding:0 16px}.login{max-width:360px;margin-top:12vh;background:#fff;border:1px solid #d8e0e4;border-radius:8px;padding:24px}.controls{display:flex;gap:10px;align-items:end;flex-wrap:wrap;background:#fff;border:1px solid #d8e0e4;border-radius:8px;padding:16px}.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(170px,1fr));gap:12px;margin-top:16px}article{background:#fff;border:1px solid #d8e0e4;border-radius:8px;padding:14px;min-height:62px}span{display:block;font-size:12px;color:#5a6970;margin-bottom:8px}strong{font-size:18px;overflow-wrap:anywhere}label{display:grid;gap:6px;font-size:13px;color:#304049}input{height:36px;border:1px solid #b9c5cb;border-radius:6px;padding:0 10px;font-size:15px}button{height:38px;border:0;border-radius:6px;background:#176b87;color:white;padding:0 14px;font-weight:700;cursor:pointer}#stop{background:#6b7280}#estop{background:#b42318}.error{color:#b42318}pre{background:#101820;color:#d6f3ff;border-radius:8px;padding:16px;overflow:auto;margin-top:16px}
</style>"""


def main() -> None:
    logging.basicConfig(level=logging.INFO)
    config = load_config(os.getenv("EVI_SUPERVISOR_CONFIG", "config.toml"))
    uvicorn.run(create_app(config), host=config.web.host, port=config.web.port)


app = create_app()


if __name__ == "__main__":
    main()
