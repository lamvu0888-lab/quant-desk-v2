"""Local, private, read-only diagnostics."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import streamlit as st
from execution_lab.store import journal
from execution_lab.view import render

st.set_page_config(page_title="Execution Lab", layout="wide")
st.title("Execution Lab")
render(journal(), local=True)
