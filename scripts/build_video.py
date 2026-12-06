import asyncio
import base64
import json
import math
import os
import re
import subprocess
import sys
import time
import requests

ACCOUNT_ID = os.environ.get("CF_ACCOUNT_ID", "").strip()
API_TOKEN = os.environ.get("CF_API_TOKEN", "").strip()
DURATION_SEC = max(10, min(180, int(os.environ.get("DURATION_SEC", "45") or "45")))
SCENE_SEC = max(3, int(os.environ.get("SCENE_SEC", "5") or "5"))
MAX_SCENES = 12
FORMAT_MODE = os.environ.get("FORMAT", "vertical_9_16").strip().lower()
LANGUAGE = os.environ.get("LANGUAGE", "en").strip().lower()
SCRIPT_TEXT = os.environ.get("SCRIPT_TEXT", "").strip()
CHARACTER_DESC = (
    os.environ.get(
        "CHARACTER_DESC",
        "Aarav, a curious and brave 12-year-old boy with expressive eyes, wearing a casual adventure hoodie",
    ).strip()
    or "Aarav, a curious and brave 12-year-old boy with expressive eyes, wearing a casual adventure hoodie"
)
SIDEKICK_DESC = (
    os.environ.get(
        "SIDEKICK_DESC",
        "a mysterious antique carved wooden box with a hidden sliding drawer and grandfather's warm presence",
    ).strip()
    or "a mysterious antique carved wooden box with a hidden sliding drawer and grandfather's warm presence"
)


def log(msg: str):
    print(msg, flush=True)


log(
    f"Starting build_video.py: account_set={bool(ACCOUNT_ID)}, token_set={bool(API_TOKEN)}, "
    f"format={FORMAT_MODE}, lang={LANGUAGE}, duration={DURATION_SEC}s, scene={SCENE_SEC}s"
)

if not ACCOUNT_ID or not API_TOKEN:
    print("ERROR: Missing CF_ACCOUNT_ID or CF_API_TOKEN.", file=sys.stderr, flush=True)
    sys.exit(1)


def clean_story_input(raw: str) -> str:
    if not raw:
        return (
            "Every night at 11:11 PM, 12-year-old Aarav hears a soft click from his grandfather's "
            "keyless wooden box. One stormy night, a tiny drawer slides out with a clue. Over seven "
            "nights, clues lead to an old photo and a diary of family adventures. What treasure would "
            "you hope to find inside? Tell us in the comments!"
        )
    no_emoji = re.sub(r"[\U00010000-\U0010ffff]", "", raw)
    lines = []
    for line in no_emoji.splitlines():
        s = line.strip()
        if not s:
            continue
        if s.lower().startswith(("main lead", "side characters")):
            continue
        if s.startswith("- "):
            continue
        lines.append(s)
    cleaned = " ".join(lines).strip()
    return cleaned if cleaned else no_emoji.strip()


SCRIPT_TEXT = clean_story_input(SCRIPT_TEXT)

HEADERS = {"Authorization": f"Bearer {API_TOKEN}"}
BASE_URL = f"https://api.cloudflare.com/client/v4/accounts/{ACCOUNT_ID}/ai/run"

LANG_NAMES = {
    "en": "English",
    "hi": "Hindi",
    "ta": "Tamil",
    "te": "Telugu",
    "kn": "Kannada",
    "ml": "Malayalam",
    "bn": "Bengali",
    "mr": "Marathi",
    "gu": "Gujarati",
}

VOICE_MAP = {
    "en": "en-IN-NeerjaNeural",
    "hi": "hi-IN-SwaraNeural",
    "ta": "ta-IN-PallaviNeural",
    "te": "te-IN-ShrutiNeural",
    "kn": "kn-IN-SapnaNeural",
    "ml": "ml-IN-SobhanaNeural",
    "bn": "bn-IN-TanishaaNeural",
    "mr": "mr-IN-AarohiNeural",
    "gu": "gu-IN-DhwaniNeural",
}


def get_dimensions(fmt: str):
    if fmt == "horizontal_16_9":
        return 1920, 1080, 28, 19
    return 1080, 1920, 120, 16


def llm_text(prompt: str, max_tokens: int = 1000) -> str:
    try:
        resp = requests.post(
            f"{BASE_URL}/@cf/meta/llama-3.1-8b-instruct",
            headers=HEADERS,
            json={"prompt": prompt, "max_tokens": max_tokens},
            timeout=75,
        )
        if not resp.ok:
            log(f"LLM HTTP {resp.status_code}: {resp.text[:200]}")
            return ""
        data = resp.json()
        result = data.get("result", {})
        if isinstance(result, dict):
            return str(result.get("response", "") or "").strip()
        return str(result or "").strip()
    except Exception as exc:
        log(f"LLM call warning: {exc}")
        return ""


def polish_scripts_for_retention(raw_script: str, lang: str, duration_sec: int):
    log("STEP 1: Preparing story scripts...")
    lang_label = LANG_NAMES.get(lang, "English")
    short_story = raw_script[:1400]
    pacing_note = (
        "Keep it snappy with a 3-second hook, one easy-sounding yet zig-zag puzzled twist, and a quick question at the end."
        if duration_sec <= 75
        else "Build a clear story arc (Hook -> Mystery Clue -> Easy-Yet-Zig-Zag Puzzle Twist -> Warm Family Takeaway + Viewer Question)."
    )

    english_script = llm_text(
        "You are a top kids animation writer. Rewrite the story below into lively, easy-to-follow "
        f"spoken English for kids. {pacing_note}\n"
        "Include playful sound cues (like 'Click!', 'Whoosh!', 'Tap, tap!') and a fun zig-zag puzzle twist "
        "inviting viewers to comment their guess. No emojis or bullet symbols.\n"
        f"Return ONLY the English story text:\n\n{short_story}",
        max_tokens=900,
    )
    if not english_script:
        english_script = short_story

    if lang == "en":
        return english_script, english_script

    narration_script = llm_text(
        f"Translate and adapt this kids story into lively, natural, expressive {lang_label} "
        "for a children's voiceover narrator. Keep the excitement, sound cues, zig-zag puzzle twist, "
        f"and ending question natural in {lang_label}. No emojis. Return ONLY the {lang_label} text:\n\n{english_script[:1400]}",
        max_tokens=1000,
    )
    if not narration_script:
        narration_script = english_script

    return narration_script, english_script


async def _save_edge_tts_async(text: str, voice: str, out_path: str):
    import edge_tts

    communicate = edge_tts.Communicate(text, voice)
    await communicate.save(out_path)


def generate_audio(narration_text: str, lang: str, duration_sec: int, out_path: str):
    log("STEP 2: Generating voiceover...")
    spoken_clean = re.sub(r"[\U00010000-\U0010ffff*#]", "", narration_text).strip() or narration_text
    primary_voice = VOICE_MAP.get(lang, "en-IN-NeerjaNeural")
    fallback_voices = [primary_voice, "en-IN-NeerjaNeural", "en-US-AriaNeural"]
    seen = set()

    for voice in fallback_voices:
        if voice in seen:
            continue
        seen.add(voice)
        log(f"Trying edge-tts voice ({voice})...")
        try:
            asyncio.run(asyncio.wait_for(_save_edge_tts_async(spoken_clean, voice, out_path), timeout=40))
            if os.path.exists(out_path) and os.path.getsize(out_path) > 0:
                log("Voiceover generated successfully.")
                return
        except Exception as exc:
            log(f"Voice {voice} error: {exc}")

    log("edge-tts fallback: generating silent audio track so build completes.")
    subprocess.run(
        [
            "ffmpeg", "-y",
            "-f", "lavfi", "-i", "anullsrc=r=24000:cl=mono",
            "-t", str(duration_sec),
            "-c:a", "libmp3lame", "-b:a", "128k
