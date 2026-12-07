from pathlib import Path

import streamlit as st


COURSE = Path(__file__).with_name("course.html")

st.set_page_config(page_title="PDi Fire Safety Training Awareness", layout="wide")

if COURSE.is_file():
    st.iframe(COURSE, tab_index=0, alt="PDi House fire safety course")
else:
    st.error("The training file is missing. Place course.html next to app.py.")
