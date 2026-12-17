"""Vercel's ASGI entrypoint. Never copy Community Cloud secrets into previews."""
import os
from pathlib import Path

import streamlit as st


def configure(env):
    # No implicit production credentials, SQLite fallback or in-process scheduler.
    names = ("SUPABASE_URL", "SUPABASE_SECRET_KEY", "SUPABASE_SERVICE_ROLE_KEY",
             "APP_ADMIN_PASSWORD", "API_FOOTBALL_KEY", "ODDS_API_KEY", "THE_ODDS_API_KEY")
    for name in names:
        env.pop(name, None)
    env.update(REQUIRE_SUPABASE="1", V4_SNAPSHOT_RESCUE="0", V4_WRITE_ENABLED="0",
               VIDALI_ISOLATED_PREVIEW="1")
    if env.get("VIDALI_MODE") != "staging":
        return "vercel_guest.py"
    if not all(env.get("STAGING_" + name, "").strip()
               for name in ("SUPABASE_URL", "SUPABASE_SECRET_KEY", "APP_ADMIN_PASSWORD")):
        raise RuntimeError("Missing isolated staging configuration")
    for name in names:
        if env.get("STAGING_" + name):
            env[name] = env["STAGING_" + name]
    return "app.py"


app = st.App(Path(__file__).with_name(configure(os.environ)))
