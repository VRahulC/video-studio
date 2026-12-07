import asyncio
import base64
import json
import math
import os
import re
import subprocess
import sys
import time
import traceback
import urllib.parse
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
            "ffmpeg", "-y", "-loglevel", "error",
            "-f", "lavfi", "-i", "anullsrc=r=24000:cl=mono",
            "-t", str(duration_sec),
            "-c:a", "libmp3lame", "-b:a", "128k",
            out_path,
        ],
        check=True,
    )


def mix_background_music(voice_path: str, music_path: str, mixed_out_path: str):
    log("STEP 3: Preparing final audio track...")
    if os.path.exists(music_path) and os.path.getsize(music_path) > 0:
        try:
            subprocess.run(
                [
                    "ffmpeg", "-y", "-loglevel", "error",
                    "-i", voice_path,
                    "-stream_loop", "-1", "-i", music_path,
                    "-filter_complex",
                    "[1:a]volume=0.12,afade=t=in:st=0:d=1[bg];[0:a][bg]amix=inputs=2:duration=first:dropout_transition=2[aout]",
                    "-map", "[aout]",
                    "-c:a", "aac", "-b:a", "192k",
                    mixed_out_path,
                ],
                check=True,
            )
            if os.path.exists(mixed_out_path) and os.path.getsize(mixed_out_path) > 0:
                return
        except Exception as exc:
            log(f"Background music mix skipped ({exc}), using voiceover directly.")

    subprocess.run(
        ["ffmpeg", "-y", "-loglevel", "error", "-i", voice_path, "-c:a", "aac", "-b:a", "192k", mixed_out_path],
        check=True,
    )


def get_audio_duration(audio_path: str, fallback_sec: int) -> float:
    try:
        probe = subprocess.check_output(
            [
                "ffprobe", "-v", "error",
                "-show_entries", "format=duration",
                "-of", "default=noprint_wrappers=1:nokey=1",
                audio_path,
            ],
            stderr=subprocess.DEVNULL,
        ).decode().strip()
        val = float(probe)
        if val > 0:
            return val
    except Exception as exc:
        log(f"ffprobe duration fallback ({exc}), using {fallback_sec}s.")
    return float(fallback_sec)


def format_srt_time(seconds: float) -> str:
    seconds = max(0.0, float(seconds))
    hrs = int(seconds // 3600)
    mins = int((seconds % 3600) // 60)
    secs = int(seconds % 60)
    millis = int(round((seconds - math.floor(seconds)) * 1000))
    if millis >= 1000:
        millis = 0
        secs += 1
    return f"{hrs:02d}:{mins:02d}:{secs:02d},{millis:03d}"


def build_english_subtitles(audio_path: str, lang: str, english_ref_text: str, duration_sec: float, srt_path: str):
    log("STEP 4: Generating English-only subtitles...")
    english_words = []
    if lang == "en":
        try:
            with open(audio_path, "rb") as f:
                audio_bytes = f.read()
            resp = requests.post(
                f"{BASE_URL}/@cf/openai/whisper",
                headers={
                    "Authorization": f"Bearer {API_TOKEN}",
                    "Content-Type": "application/octet-stream",
                },
                params={"language": "en"},
                data=audio_bytes,
                timeout=75,
            )
            if resp.ok:
                words_raw = resp.json().get("result", {}).get("words", [])
                if isinstance(words_raw, list):
                    english_words = [
                        w for w in words_raw
                        if isinstance(w, dict) and str(w.get("word", "")).strip()
                    ]
        except Exception as exc:
            log(f"Whisper skipped ({exc}), using timed English subtitles.")

    if english_words:
        srt_lines = []
        chunk_size = 3
        idx = 1
        for i in range(0, len(english_words), chunk_size):
            group = english_words[i : i + chunk_size]
            phrase = re.sub(r"[\r\n]+", " ", " ".join(str(w["word"]).strip() for w in group)).strip()
            start_t = float(group[0].get("start", 0.0))
            end_t = max(start_t + 0.4, float(group[-1].get("end", start_t + 1.0)))
            if phrase:
                srt_lines.append(f"{idx}\n{format_srt_time(start_t)} --> {format_srt_time(end_t)}\n{phrase}\n")
                idx += 1
        if srt_lines:
            with open(srt_path, "w", encoding="utf-8") as f:
                f.write("\n".join(srt_lines))
            return

    clean_ref = re.sub(r"[\U00010000-\U0010ffff*#]", "", english_ref_text)
    words = [w for w in re.split(r"\s+", clean_ref.strip()) if w] or ["Story", "time!"]
    chunks = [" ".join(words[i : i + 3]) for i in range(0, len(words), 3)]
    step = duration_sec / max(1, len(chunks))
    srt_lines = []
    for i, phrase in enumerate(chunks):
        start_t = i * step
        end_t = max(start_t + 0.5, min(duration_sec, (i + 1) * step))
        srt_lines.append(f"{i + 1}\n{format_srt_time(start_t)} --> {format_srt_time(end_t)}\n{phrase}\n")

    with open(srt_path, "w", encoding="utf-8") as f:
        f.write("\n".join(srt_lines))


def fallback_chunks(script: str, count: int):
    parts = [s.strip() for s in re.split(r"[.!?।|,\n]+", script) if s.strip()] or ["colorful 3D kids adventure"]
    chunk_size = max(1, math.ceil(len(parts) / count))
    chunks = [" ".join(parts[i : i + chunk_size]) for i in range(0, len(parts), chunk_size)]
    while len(chunks) < count:
        chunks.append(chunks[-1])
    return chunks[:count]


def plan_scenes_with_ai(english_script: str, character_desc: str, sidekick_desc: str, num_scenes: int, fmt: str):
    aspect_hint = (
        "vertical 9:16 portrait framing with generous headroom above characters"
        if fmt == "vertical_9_16"
        else "widescreen 16:9 cinematic framing with generous headroom"
    )
    log(f"STEP 5: Planning {num_scenes} scenes ({aspect_hint})...")
    prompt = (
        "You are a top children's 3D animation director. "
        f"Main hero: {character_desc}. Sidekick/buddy: {sidekick_desc}. Framing: {aspect_hint}. "
        f"Break the story into {num_scenes} sequential visual shots IN ENGLISH. "
        "Rules:\n"
        "- Shot 1 must have a bold, surprising hook visual.\n"
        "- Shift character positions, sidekick reactions, and camera angles every shot.\n"
        "- Keep characters well-framed with plenty of headroom and open space near the bottom edge so lower subtitles never cover faces.\n"
        f"Return ONLY a valid JSON array of {num_scenes} English strings. No markdown, no extra text.\n\n"
        f"Story:\n{english_script[:1200]}"
    )
    raw = llm_text(prompt, max_tokens=900)
    if raw:
        try:
            match = re.search(r"\[[\s\S]*\]", raw)
            if match:
                scenes = json.loads(match.group(0))
                if isinstance(scenes, list) and len(scenes) >= num_scenes:
                    cleaned = [str(s).strip() for s in scenes[:num_scenes] if str(s).strip()]
                    if len(cleaned) == num_scenes:
                        return cleaned
        except Exception as exc:
            log(f"Scene JSON parse fallback ({exc}), using story chunks.")
    return fallback_chunks(english_script, num_scenes)


def save_metadata(english_script: str, narration_script: str, fmt: str, lang: str, out_path: str):
    log("Generating metadata.txt...")
    format_label = "Shorts / Reels (9:16)" if fmt == "vertical_9_16" else "Long-Form Video (16:9)"
    lang_label = LANG_NAMES.get(lang, "English")

    meta = llm_text(
        f"For a {format_label} kids 3D story narrated in {lang_label} with English subtitles, provide:\n"
        "1) 4 high-CTR kid-friendly titles\n"
        "2) A 2-line engaging description\n"
        "3) One fun 'easy-but-zig-zag puzzled' comment question to spark replies\n"
        "4) 10 relevant hashtags\n"
        "5) One vivid 3D thumbnail prompt with expressive faces and bright colors\n"
        f"Story:\n{english_script[:1000]}",
        max_tokens=500,
    )
    if not meta:
        meta = (
            "Titles: Mystery of the 11:11 Box!\n"
            "Comment Question: Which clue would surprise you most—and why?\n"
            "#KidsStories #3DAnimation #Shorts #Reels"
        )

    with open(out_path, "w", encoding="utf-8") as f:
        f.write(
            f"Format: {format_label}\n"
            f"Voice Language: {lang_label}\n"
            f"Subtitles: English\n\n"
            f"{meta}\n\n"
            f"--- SPOKEN NARRATION SCRIPT ---\n{narration_script}\n"
        )


def try_pollinations_image(prompt: str, out_w: int, out_h: int, seed: int, out_path: str) -> bool:
    try:
        encoded = urllib.parse.quote(prompt[:420], safe="")
        url = (
            f"https://gen.pollinations.ai/image/{encoded}"
            f"?model=flux&width={out_w}&height={out_h}&seed={seed}"
        )
        resp = requests.get(url, timeout=60)
        if resp.ok and resp.content and len(resp.content) > 2000:
            with open(out_path, "wb") as f:
                f.write(resp.content)
            return True
    except Exception as exc:
        log(f"Pollinations backup skipped: {exc}")
    return False


def create_fallback_scene_image(scene_idx: int, direction: str, out_w: int, out_h: int, out_path: str):
    palettes = [
        ("0x2b5876", "0x4e4376"),
        ("0x1e3c72", "0x2a5298"),
        ("0x3a1c71", "0xd76d77"),
        ("0x134e5e", "0x71b280"),
    ]
    c1, c2 = palettes[scene_idx % len(palettes)]
    safe_label = re.sub(r"[^A-Za-z0-9 ,.!?'-]", "", direction)[:48].replace(":", " ").replace("'", "")
    if not safe_label:
        safe_label = f"Scene {scene_idx + 1}"
    y_pos = int(out_h * 0.28)
    vf = (
        f"geq=r='{int(c1[2:4],16)}+({int(c2[2:4],16)}-{int(c1[2:4],16)})*Y/{out_h}':"
        f"g='{int(c1[4:6],16)}+({int(c2[4:6],16)}-{int(c1[4:6],16)})*Y/{out_h}':"
        f"b='{int(c1[6:8],16)}+({int(c2[6:8],16)}-{int(c1[6:8],16)})*Y/{out_h}',"
        f"drawtext=fontfile=/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf:"
        f"text='SCENE {scene_idx + 1}':fontcolor=white@0.9:fontsize=44:x=(w-text_w)/2:y={y_pos},"
        f"drawtext=fontfile=/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf:"
        f"text='{safe_label}':fontcolor=white@0.85:fontsize=28:x=(w-text_w)/2:y={y_pos + 68}"
    )
    subprocess.run(
        [
            "ffmpeg", "-y", "-loglevel", "error",
            "-f", "lavfi", "-i", f"color=c=black:s={out_w}x{out_h}:d=1",
            "-vf", vf,
            "-frames:v", "1",
            out_path,
        ],
        check=True,
    )


def generate_image(scene_idx: int, direction: str, prompt: str, out_w: int, out_h: int, out_path: str):
    log(f"Generating scene {scene_idx + 1} for ({out_w}x{out_h}): {prompt[:65]}...")
    backoffs = [6, 12]
    last_err = None

    for attempt in range(len(backoffs) + 1):
        try:
            resp = requests.post(
                f"{BASE_URL}/@cf/black-forest-labs/flux-1-schnell",
                headers=HEADERS,
                json={"prompt": prompt, "steps": 4},
                timeout=90,
            )
            if resp.status_code == 429:
                last_err = RuntimeError(f"flux-1-schnell HTTP 429: {resp.text[:200]}")
                if attempt < len(backoffs):
                    wait_s = backoffs[attempt]
                    log(f"Rate-limited (429) on scene {scene_idx + 1}; retrying in {wait_s}s...")
                    time.sleep(wait_s)
                    continue
                break
            if not resp.ok:
                raise RuntimeError(f"flux-1-schnell HTTP {resp.status_code}: {resp.text[:250]}")
            data = resp.json()
            img_b64 = data.get("result", {}).get("image")
            if not img_b64:
                raise RuntimeError(f"No image returned by flux-1-schnell: {str(data)[:200]}")
            with open(out_path, "wb") as f:
                f.write(base64.b64decode(img_b64))
            return
        except Exception as exc:
            last_err = exc
            if "429" not in str(exc) and attempt == 0:
                break

    log(f"Cloudflare image unavailable ({last_err}); trying backup image generator...")
    if try_pollinations_image(prompt, out_w, out_h, seed=1000 + scene_idx, out_path=out_path):
        log(f"Backup image generated for scene {scene_idx + 1}.")
        return

    log(f"Using fallback scene card for scene {scene_idx + 1}.")
    create_fallback_scene_image(scene_idx, direction, out_w, out_h, out_path)


def motion_filter(scene_idx: int, frames: int, out_w: int, out_h: int) -> str:
    mode = scene_idx % 2
    base = f"scale={out_w}:{out_h}:force_original_aspect_ratio=increase,crop={out_w}:{out_h},"
    if mode == 0:
        zp = f"zoompan=z='min(zoom+0.0008,1.14)':x='(iw-iw/zoom)/2':y='(ih-ih/zoom)/2':d={frames}:s={out_w}x{out_h}:fps=25"
    else:
        zp = f"zoompan=z='if(eq(on,1),1.14,max(zoom-0.0008,1.0))':x='(iw-iw/zoom)/2':y='(ih-ih/zoom)/2':d={frames}:s={out_w}x{out_h}:fps=25"
    return base + zp


def main():
    os.makedirs("build", exist_ok=True)
    raw_voice_path = "build/raw_voice.mp3"
    audio_path = "build/voiceover.m4a"
    srt_path = "build/captions.srt"
    meta_path = "build/metadata.txt"
    music_path = "assets/bg_music.mp3"

    out_w, out_h, margin_v, font_size = get_dimensions(FORMAT_MODE)

    narration_script, english_script = polish_scripts_for_retention(SCRIPT_TEXT, LANGUAGE, DURATION_SEC)
    generate_audio(narration_script, LANGUAGE, DURATION_SEC, raw_voice_path)
    mix_background_music(raw_voice_path, music_path, audio_path)
    save_metadata(english_script, narration_script, FORMAT_MODE, LANGUAGE, meta_path)

    actual_duration = min(float(DURATION_SEC), get_audio_duration(audio_path, DURATION_SEC))
    build_english_subtitles(audio_path, LANGUAGE, english_script, actual_duration, srt_path)

    num_scenes = max(1, min(MAX_SCENES, math.ceil(actual_duration / SCENE_SEC)))
    per_scene_dur = max(1.0, actual_duration / num_scenes)
    scene_directions = plan_scenes_with_ai(
        english_script, CHARACTER_DESC, SIDEKICK_DESC, num_scenes, FORMAT_MODE
    )

    log("STEP 6: Rendering 3D images and motion clips...")
    clip_paths = []
    for idx, direction in enumerate(scene_directions):
        img_file = f"build/scene_{idx:03d}.jpg"
        clip_file = f"build/clip_{idx:03d}.mp4"
        visual_prompt = (
            f"3D Pixar and Disney style kids animation still. Hero: {CHARACTER_DESC}. "
            f"Sidekick: {SIDEKICK_DESC}. Shot action & camera: {direction}. "
            "Medium-wide or medium shot with generous headroom and open ground/floor space at the bottom, "
            "faces positioned in the upper-middle frame, expressive faces, bright cheerful colors, "
            "soft 3D lighting, clean kid-friendly composition, no text or watermarks."
        )
        generate_image(idx, direction, visual_prompt, out_w, out_h, img_file)

        frames = max(25, int(round(per_scene_dur * 25)))
        subprocess.run(
            [
                "ffmpeg", "-y", "-loglevel", "error",
                "-loop", "1", "-i", img_file,
                "-vf", motion_filter(idx, frames, out_w, out_h),
                "-t", f"{per_scene_dur:.2f}",
                "-c:v", "libx264", "-pix_fmt", "yuv420p", clip_file,
            ],
            check=True,
        )
        clip_paths.append(clip_file)

    concat_list = "build/clips.txt"
    with open(concat_list, "w", encoding="utf-8") as f:
        for cp in clip_paths:
            f.write(f"file '{os.path.abspath(cp)}'\n")

    log("STEP 7: Stitching video and burning English white-on-black subtitles...")
    subtitle_style = (
        f"FontName=DejaVu Sans,FontSize={font_size},Bold=1,"
        f"PrimaryColour=&H00FFFFFF,BackColour=&H80000000,"
        f"BorderStyle=3,Outline=1,Shadow=0,Alignment=2,MarginV={margin_v}"
    )
    subprocess.run(
        [
            "ffmpeg", "-y", "-loglevel", "error",
            "-f", "concat", "-safe", "0", "-i", concat_list,
            "-i", audio_path,
            "-vf", f"subtitles=build/captions.srt:force_style='{subtitle_style}'",
            "-c:v", "libx264", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "192k",
            "-t", f"{actual_duration:.2f}", "final_video.mp4",
        ],
        check=True,
    )
    log("Done! final_video.mp4 and build/metadata.txt created.")


if __name__ == "__main__":
    try:
        main()
    except Exception:
        traceback.print_exc()
        sys.exit(1)
