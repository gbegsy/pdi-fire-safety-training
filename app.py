from base64 import b64decode
from contextlib import closing
import csv
from datetime import datetime, timezone
import hashlib
import hmac
import io
import json
import os
from pathlib import Path
import re
import sqlite3
from tempfile import TemporaryDirectory

import streamlit as st


COURSE = Path(__file__).with_name("course.html")
REVIEW_DB = Path(os.environ.get("PDI_REVIEW_DB", str(COURSE.with_name("review_feedback.sqlite3"))))
EXPORT_KEY_HASH = "35ed6bf98aeec0066d0a30fbe354339e8ee89e2531cc5b7d4a21515d808b88ac"
REVIEW_FIELDS = ("Reference", "Reviewer", "Section or timestamp", "Category", "Comment", "Submitted (UTC)")


def connect_reviews():
    connection = sqlite3.connect(REVIEW_DB, timeout=10)
    connection.execute(
        """CREATE TABLE IF NOT EXISTS reviews (
            id INTEGER PRIMARY KEY,
            reviewer TEXT NOT NULL,
            section TEXT NOT NULL,
            category TEXT NOT NULL,
            comment TEXT NOT NULL,
            submitted TEXT NOT NULL
        )"""
    )
    return connection


def feedback_csv(rows):
    def safe_cell(value):
        value = str(value)
        if value.lstrip().startswith(("=", "+", "-", "@")) or value.startswith(("\t", "\r", "\n")):
            return "'" + value
        return value

    output = io.StringIO(newline="")
    writer = csv.writer(output)
    writer.writerow(REVIEW_FIELDS)
    writer.writerows([safe_cell(value) for value in row] for row in rows)
    return output.getvalue().encode("utf-8-sig")


def review_feedback():
    with st.expander("Reviewer feedback"):
        st.write("Use this before the course is finalised. Include the slide, section or video timestamp and what you think should change.")
        st.caption("This course link is public. Keep comments about the training and leave out personal or confidential information.")
        with st.form("course_review", clear_on_submit=False):
            reviewer = st.text_input("Name (optional)", max_chars=100)
            section = st.text_input("Slide, section or timestamp", max_chars=150, placeholder="For example, 1:02 or Fire Warden slide 2")
            category = st.selectbox("Feedback category", ["General", "Content or procedure", "Narration or subtitles", "Layout or accessibility", "Quiz or navigation"])
            comment = st.text_area("Comment and suggested change", max_chars=3000)
            submitted = st.form_submit_button("Submit feedback")
        if submitted:
            if not section.strip() or not comment.strip():
                st.error("Enter a slide, section or timestamp and a comment.")
            else:
                values = (reviewer.strip(), section.strip(), category, comment.strip(), datetime.now(timezone.utc).isoformat(timespec="seconds"))
                try:
                    with closing(connect_reviews()) as db, db:
                        cursor = db.execute(
                            "INSERT INTO reviews (reviewer, section, category, comment, submitted) VALUES (?, ?, ?, ?, ?)",
                            values,
                        )
                    st.session_state["review_receipt"] = (cursor.lastrowid, *values)
                except (sqlite3.Error, OSError):
                    st.error("Feedback could not be saved. Your text is still in the form. Please try again.")
        if "review_receipt" in st.session_state:
            receipt = st.session_state["review_receipt"]
            st.success(f"Feedback saved. Reference {receipt[0]}.")
            st.download_button("Download a copy of your feedback", feedback_csv([receipt]), "pdi-review-receipt.csv", "text/csv", on_click="ignore")

        st.divider()
        st.caption("Course owner export")
        access_key = st.text_input("Export access code", type="password")
        if access_key and hmac.compare_digest(hashlib.sha256(access_key.encode()).hexdigest(), EXPORT_KEY_HASH):
            try:
                with closing(connect_reviews()) as db:
                    rows = db.execute("SELECT id, reviewer, section, category, comment, submitted FROM reviews ORDER BY id").fetchall()
                st.download_button("Download all reviewer feedback", feedback_csv(rows), "pdi-course-review.csv", "text/csv", on_click="ignore")
            except (sqlite3.Error, OSError):
                st.error("Feedback export is temporarily unavailable.")


def update_warden_narration(html):
    audio_pattern = r"(?m)^( +player\.src=)(\[.*?\])(\[wardenSlide\];)$"
    cue_pattern = r"(?m)^( +const transcript=)(\[.*?\])(\[wardenSlide\];)$"
    audio = re.search(audio_pattern, html)
    captions = re.search(cue_pattern, html)
    if audio is None or captions is None:
        raise ValueError("The Fire Warden audio or subtitle data could not be found.")

    tracks = json.loads(audio[2])
    cues = json.loads(captions[2])
    for index, name in ((0, "ready"), (3, "roll")):
        encoded = COURSE.with_name(f"warden-{name}-narration.b64").read_text(encoding="ascii").strip()
        tracks[index] = f"data:audio/mpeg;base64,{encoded}"

    def shift(rows, seconds):
        return [[round(start + seconds, 3), round(end + seconds, 3), text]
                for start, end, text in rows]

    # Slide 1 replaces 13.10–23.20 with the 10.64-second Sulafat take.
    cues[0] = cues[0][:3] + [
        [13.1, 17.42, "Find the Fire Evacuation Plan on PDi SharePoint."],
        [18.18, 23.43, "Search for PDi-HS-PRO-004."],
    ] + shift(cues[0][4:], .54)

    # Slide 4 inserts the 8.36-second Sulafat take after the Paxton email explanation.
    cues[3][0][1] = 9.55
    cues[3] = cues[3][:1] + [
        [10.0, 12.86, "Use Paxton for staff and contractors."],
        [13.2, 17.62, "Check the Sign In App visitor register for visitors who signed in at reception."],
    ] + shift(cues[3][1:], 8.36)

    html = re.sub(audio_pattern, lambda m: m[1] + json.dumps(tracks) + m[3], html, count=1)
    return re.sub(cue_pattern, lambda m: m[1] + json.dumps(cues) + m[3], html, count=1)


def warden_course_html():
    html = COURSE.read_text(encoding="utf-8")
    # Apply the review corrections to the embedded course at render time.
    replacements = (
        ("https://pdi.egnyte.com/app/index.do#storage/dashboard/", "https://pdiltdcom.sharepoint.com/_layouts/15/search.aspx?q=PDi-HS-PRO-004"),
        (">PDi Egnyte</a> · Search for PDi-HS-PRO-004.", ">Find the Fire Evacuation Plan on PDi SharePoint</a> (PDi-HS-PRO-004)."),
        ("a list of people recorded as being in the building when the alarm went off.", "a list of staff and contractors recorded as being in the building when the alarm went off."),
        ("Account for workers and signed-in visitors. Check discrepancies with the other wardens.", "Use Paxton for staff and contractors. Use the Sign In App visitor register to account for visitors who signed in on the reception tablet. Check discrepancies with the other wardens."),
        ("[51.12, 50.72, \"In a drill, give the all-clear before anyone re-enters.\"]", "[51.17, 54.23, \"In a drill, give the all-clear before anyone re-enters.\"]"),
        ("transcript.find(([start,end])=>start<=now&&now<end+.12)", "transcript.findLast(([start,end])=>start<=now&&now<end)"),
        ("position:sticky;bottom:0;z-index:2;max-width:64ch", "max-width:64ch"),
    )
    for previous, revised in replacements:
        html = html.replace(previous, revised, 1)
    # Put the original timed captions below the video instead of on the slide.
    html = html.replace('track kind="captions"', 'track kind="metadata"', 1)
    html = html.replace("srclang=\"en-GB\" label=\"English\" default></video></section>", "srclang=\"en-GB\" label=\"English\"></video>\n<div id=\"film-subtitles\" aria-label=\"Video subtitles\">\n    <button type=\"button\" id=\"film-subtitles-toggle\" aria-pressed=\"true\" aria-controls=\"film-subtitles-text\">Subtitles on</button>\n    <p id=\"film-subtitles-text\"></p>\n</div>\n<script>\n(() => {\n  const video = document.getElementById('training-film');\n  const track = video.querySelector('track').track;\n  const toggle = document.getElementById('film-subtitles-toggle');\n  const output = document.getElementById('film-subtitles-text');\n  let enabled = true;\n  const update = () => {\n    output.textContent = enabled\n      ? Array.from(track.activeCues || [], cue => cue.getCueAsHTML().textContent).join('\\n')\n      : '';\n  };\n  track.mode = 'hidden';\n  track.addEventListener('cuechange', update);\n  toggle.addEventListener('click', () => {\n    enabled = !enabled;\n    toggle.setAttribute('aria-pressed', String(enabled));\n    toggle.textContent = enabled ? 'Subtitles on' : 'Subtitles off';\n    output.hidden = !enabled;\n    update();\n  });\n})();\n</script>\n</section>", 1)
    html = html.replace("</style>", """\n
#film-subtitles { margin: .85rem 0 1.25rem; }
#film-subtitles-toggle { font-size: .875rem; margin: 0 0 .35rem; }
#film-subtitles-text { min-height: 3.25em; margin: 0; padding: .55rem .85rem;
  box-sizing: content-box; background: #0d2c40; color: #fff;
  font-size: clamp(1rem, 2vw, 1.25rem); line-height: 1.4;
  white-space: pre-line; overflow-wrap: anywhere; text-align: center; border-radius: .25rem; }
</style>""", 1)
    # Pause after prevention, before the fire alarm instructions begin.
    html = html.replace('<script>\n(() => {\n  const video =', "<section id=\"paxton-checkpoint\" class=\"warden-duty\" hidden aria-labelledby=\"paxton-title\">\n  <h2 id=\"paxton-title\">Staff and contractors: sign in and out</h2>\n  <p>Use your fob on the Paxton reader when you enter and leave PDi House. This helps Fire Wardens keep the muster list accurate.</p>\n  <p>The evacuation slide shows the black Paxton reader beside the green emergency door-release button.</p>\n  <button id=\"paxton-continue\" type=\"button\">Continue to fire alarm and evacuation</button>\n</section>\n<script>\n(() => {\n  const video =", 1)
    html = html.replace("  track.mode = 'hidden';", "  const checkpoint = document.getElementById('paxton-checkpoint');\n  const resume = document.getElementById('paxton-continue');\n  const preventionEnd = 33;\n  let checkpointShown = false;\n  video.addEventListener('timeupdate', () => {\n    if (checkpointShown || video.paused || video.currentTime < preventionEnd) return;\n    checkpointShown = true;\n    video.pause();\n    if (video.currentTime < 36.4) video.currentTime = preventionEnd;\n    checkpoint.hidden = false;\n    resume.focus();\n    checkpoint.scrollIntoView({block: 'nearest'});\n  });\n  resume.addEventListener('click', () => {\n    checkpoint.hidden = true;\n    video.focus();\n    video.play().catch(() => {});\n  });\n  track.mode = 'hidden';", 1)
    html = html.replace("Array.from(track.activeCues || [], cue => cue.getCueAsHTML().textContent).join('\\n')",
                        "Array.from(track.activeCues || []).at(-1)?.getCueAsHTML().textContent || ''", 1)
    html = html.replace("  resume.addEventListener('click', () => {", "  video.addEventListener('play', () => { checkpoint.hidden = true; });\n  resume.addEventListener('click', () => {", 1)
    html = update_warden_narration(html)
    return html


st.set_page_config(page_title="PDi Fire Safety Training Awareness", layout="wide")

if COURSE.is_file():
    with st.expander("Visiting PDi House", expanded=True):
        st.markdown(
            "1. **Sign in** using Sign In App on the reception tablet when you arrive and complete the visitor induction.\n"
            "2. **Wear your visitor badge** visibly throughout your visit.\n"
            "3. **Sign out** using Sign In App on the reception tablet when you leave."
        )
        st.write(
            "If reception is unstaffed, your host must make sure you complete the visitor "
            "induction and escort you at all times."
        )
        photos = json.loads(COURSE.with_name("visitor_photos.json").read_text(encoding="utf-8"))
        tablet, badge = st.columns(2)
        tablet.image(b64decode(photos["tablet"]), caption="Reception sign-in and sign-out tablet", width=320)
        badge.image(b64decode(photos["badge"]), caption="PDi visitor badge", width=320)

    with TemporaryDirectory(prefix="pdi-course-") as directory:
        updated_course = Path(directory) / COURSE.name
        updated_course.write_text(warden_course_html(), encoding="utf-8")
        st.iframe(updated_course, tab_index=0, alt="PDi House fire safety course")
else:
    st.error("The training file is missing. Place course.html next to app.py.")


review_feedback()
