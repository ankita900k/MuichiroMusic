"""Owner HQ routes stripped of heavy HTML/CSS/JS dashboard UI for low RAM & bandwidth.

All owner operations remain available inside Telegram via /control (/controlroom).
"""
from __future__ import annotations

from fastapi import Depends, HTTPException
from fastapi.responses import JSONResponse

import core.monitoring as monitoring


def register_owner_routes(app, require_monitor_auth) -> None:
    """Register minimal JSON-only owner status route (no website UI)."""

    def _owner_only(account: dict) -> dict:
        if account.get("role") != "owner":
            raise HTTPException(status_code=403, detail="Owner access required.")
        return account

    @app.get("/owner")
    async def owner_status(account: dict = Depends(require_monitor_auth)):
        _owner_only(account)
        return JSONResponse(
            {
                "ok": True,
                "ui": "disabled",
                "message": "Web dashboard removed to minimize RAM and bandwidth. Use /control in Telegram.",
                "monitor_db_enabled": monitoring.MONITOR_DB_ENABLED,
            }
        )
