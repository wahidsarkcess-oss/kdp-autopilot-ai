"""How to switch an optional tool on, in words that fit where the app runs."""

from __future__ import annotations

from kdp_autopilot.services.bootstrap import AppContext


def switched_off(ctx: AppContext, tool: str, setting: str) -> str:
    """The message for a tool that is off. Online there is no .env file to edit, only the app's Secrets."""
    where = ("on share.streamlit.io open the app's Settings > Secrets, add the line "
             f"`{setting} = \"true\"`, save, then reboot the app" if ctx.settings.cloud_mode else
             f"put `{setting}=true` in the .env file, then restart the app")
    return f"{tool} is switched off. To switch it on, {where}."
