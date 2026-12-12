import importlib
import streamlit as st
from engine import load_config
import helpers
from helpers import build_two_step_streaming_chains
importlib.reload(helpers)

st.set_page_config(page_title="Rock Hard Shafts | War Room", layout="wide")

import hmac as _hmac

def require_warroom_pin() -> None:
    try:
        expected_pin = str(st.secrets.get("APP_PIN", "")).strip()
    except Exception:
        expected_pin = ""
    if not expected_pin:
        return
    if st.session_state.get("warroom_authenticated", False):
        return
    st.markdown("### 🏒 Rock Hard Shafts War Room")
    st.caption("Protected league dashboard — enter PIN to unlock.")
    with st.form("warroom_pin_form", clear_on_submit=True):
        entered_pin = st.text_input("Access PIN", type="password", max_chars=20)
        submitted = st.form_submit_button("Unlock War Room", use_container_width=True)
    if submitted:
        if _hmac.compare_digest(entered_pin.strip(), expected_pin):
            st.session_state["warroom_authenticated"] = True
            st.rerun()
        else:
            st.error("Incorrect PIN.")
    st.stop()

require_warroom_pin()
st.title("🏒 Rock Hard Shafts  War Room Optimizer")

try:
    helpers.render_war_room(load_config())
except Exception as e:
    st.exception(e)