"""Start tests of the existing sign-in form after the public navigation step."""
from pathlib import Path

from streamlit.testing.v1 import AppTest


def login_page():
    app = AppTest.from_file(str(Path(__file__).resolve().parents[1] / "app.py"))
    app.session_state["_show_login"] = True
    return app.run()
