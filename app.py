from base64 import b64decode, b64encode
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


SOUNDTRACK = COURSE.with_name("soundtrack")


def media_uri(filename, media_type):
    encoded = b64encode((SOUNDTRACK / filename).read_bytes()).decode("ascii")
    return f"data:{media_type};base64,{encoded}"


def update_course_soundtrack(html):
    timing = json.loads((SOUNDTRACK / "timing.json").read_text(encoding="utf-8"))["tracks"]
    indices = (0, 1, 2, 3, 4, 6)
    tracks = [None] * 7
    cues = [[] for _ in tracks]
    for index in indices:
        tracks[index] = media_uri(f"warden-{index}.mp3", "audio/mpeg")
        cues[index] = timing[f"warden-{index}.wav"]["cues"]

    audio_pattern = r"(?m)^( +player\.src=)\[.*?\](\[wardenSlide\];)$"
    cue_pattern = r"(?m)^( +const transcript=)\[.*?\](\[wardenSlide\];)$"
    html, audio_count = re.subn(audio_pattern, lambda m: m[1] + json.dumps(tracks) + m[2], html, count=1)
    html, cue_count = re.subn(cue_pattern, lambda m: m[1] + json.dumps(cues) + m[2], html, count=1)
    if (audio_count, cue_count) != (1, 1):
        raise ValueError("The Fire Warden audio or subtitle data could not be replaced.")

    video_names = iter(("awareness.mp4", "demo.mp4"))
    html, video_count = re.subn(
        r"data:video/mp4;base64,[A-Za-z0-9+/=]+",
        lambda _: media_uri(next(video_names), "video/mp4"),
        html,
        count=2,
    )
    if video_count != 2:
        raise ValueError("The awareness film and extinguisher demo could not be replaced.")
    return html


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
    html = html.replace("Array.from(track.activeCues || [], cue => cue.getCueAsHTML().textContent).join('\\n')",
                        "Array.from(track.activeCues || []).at(-1)?.getCueAsHTML().textContent || ''", 1)
    html = update_course_soundtrack(html)
    paxton_audio = media_uri("security-fob.mp3", "audio/mpeg")
    paxton_slide = "<section id=\"paxton-checkpoint\" class=\"warden-duty\" hidden aria-labelledby=\"paxton-title\">\n  <h2 id=\"paxton-title\" tabindex=\"-1\">Staff and contractors: use your security fob</h2>\n  <div class=\"paxton-layout\">\n    <ul>\n      <li>Use your security fob on the reader every time you enter or leave PDi House.</li>\n      <li>This helps Fire Wardens keep the muster list accurate.</li>\n      <li>The photo shows the black fob reader beside the green emergency door-release button.</li>\n    </ul>\n    <figure><img src=\"data:image/jpeg;base64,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\" alt=\"Black security fob reader to the left of the green emergency door-release button\"><figcaption>Security fob reader and emergency door release</figcaption></figure>\n  </div>\n  <audio id=\"paxton-voice\" preload=\"none\" src=\"PAxtonNarrationPlaceholder\"></audio>\n  <div class=\"paxton-actions\">\n    <button id=\"paxton-play\" type=\"button\">Play narration</button>\n    <button id=\"paxton-continue\" type=\"button\">Continue to fire alarm and evacuation</button>\n  </div>\n</section>".replace("PAxtonNarrationPlaceholder", paxton_audio)
    caption_script_start = '<script>\n(() => {\n  const video ='
    html = html.replace(caption_script_start, paxton_slide + "\n" + caption_script_start, 1)
    html = html.replace("  track.mode = 'hidden';", "  const checkpoint = document.getElementById('paxton-checkpoint');\n  const resume = document.getElementById('paxton-continue');\n  const narration = document.getElementById('paxton-voice');\n  const playNarration = document.getElementById('paxton-play');\n  const filmSubtitles = document.getElementById('film-subtitles');\n  const preventionEnd = 33;\n  const evacuationStart = 35.85;\n  const narrationRate = 0.90;\n  video.defaultPlaybackRate = narrationRate;\n  video.playbackRate = narrationRate;\n  narration.defaultPlaybackRate = narrationRate;\n  narration.playbackRate = narrationRate;\n  let checkpointShown = false;\n\n  const startNarration = () => narration.play().catch(() => {});\n  narration.addEventListener('play', () => { playNarration.textContent = 'Pause narration'; });\n  narration.addEventListener('pause', () => { playNarration.textContent = 'Play narration'; });\n  narration.addEventListener('ended', () => { playNarration.textContent = 'Replay narration'; });\n  playNarration.addEventListener('click', () => {\n    if (narration.paused) startNarration();\n    else narration.pause();\n  });\n\n  video.addEventListener('timeupdate', () => {\n    if (checkpointShown || video.paused || video.currentTime < preventionEnd) return;\n    checkpointShown = true;\n    video.pause();\n    video.currentTime = preventionEnd;\n    video.hidden = true;\n    filmSubtitles.hidden = true;\n    checkpoint.hidden = false;\n    document.getElementById('paxton-title').focus({preventScroll: true});\n    checkpoint.scrollIntoView({block: 'nearest'});\n    startNarration();\n  });\n  resume.addEventListener('click', () => {\n    narration.pause();\n    checkpoint.hidden = true;\n    output.textContent = '';\n    video.currentTime = evacuationStart;\n    video.hidden = false;\n    filmSubtitles.hidden = false;\n    video.focus({preventScroll: true});\n    video.scrollIntoView({block: 'nearest'});\n    video.play().catch(() => {});\n  });\n" + "  track.mode = 'hidden';", 1)
    html = html.replace("</style>", "\n#training-film[hidden], #film-subtitles[hidden], #paxton-checkpoint[hidden] { display: none !important; }\n#paxton-checkpoint { min-height: 19rem; padding: clamp(1.1rem, 3vw, 2rem); }\n.paxton-layout { display: grid; grid-template-columns: minmax(0, 1fr) minmax(12rem, 20rem); gap: 1.25rem; align-items: start; }\n.paxton-layout ul { margin: .4rem 0; padding-left: 1.3em; }\n.paxton-layout li { margin-bottom: .65rem; }\n.paxton-layout figure { margin: 0; }\n.paxton-layout img { width: 100%; display: block; border-radius: .35rem; }\n.paxton-layout figcaption { margin-top: .35rem; font-size: .875rem; }\n@media (prefers-reduced-motion: no-preference) { #paxton-checkpoint:not([hidden]) { animation: paxton-enter .18s ease-out; } @keyframes paxton-enter { from { opacity: .45; transform: translateY(.25rem); } to { opacity: 1; transform: none; } } }\n.paxton-actions { display: flex; flex-wrap: wrap; gap: .65rem; margin-top: 1.15rem; }\n@media(max-width: 620px) { .paxton-layout { grid-template-columns: 1fr; } .paxton-layout figure { max-width: 20rem; } }\n" + "</style>", 1)
    html = html.replace(" player.preload='metadata';", " player.preload='metadata';\n player.defaultPlaybackRate=0.90;\n player.playbackRate=0.90;", 1)
    html = html.replace("   const video=body.querySelector('.warden-demo-video');", "   const video=body.querySelector('.warden-demo-video');\n   video.defaultPlaybackRate=0.90;\n   video.playbackRate=0.90;", 1)
    html = re.sub(r"<footer>[^<]*</footer>", "", html, count=1)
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
