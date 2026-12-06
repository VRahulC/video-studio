import base64
import json
import math
import os
import re
import subprocess
import requests

ACCOUNT_ID = os.environ["CF_ACCOUNT_ID"]
API_TOKEN = os.environ["CF_API_TOKEN"]
DURATION_SEC = int(os.environ.get("DURATION_SEC", "45"))
SCENE_SEC = int(os.environ.get("SCENE_SEC", "4"))
FORMAT_MODE = os.environ.get("FORMAT", "vertical_9_16").strip().lower()
LANGUAGE = os.environ.get("LANGUAGE", "en").strip().lower()
SCRIPT_TEXT = os.environ["SCRIPT_TEXT"].strip()
CHARACTER_DESC = os.environ.get(
    "CHARACTER_DESC",
    "a cute curious 6-year-old boy named Leo with big expressive eyes, a red cap, and a bright yellow hoodie",
).strip()
SIDEKICK_DESC = os.environ.get(
    "SIDEKICK_DESC",
    "a tiny friendly baby bluebird with a bright orange beak and expressive eyes",
).strip()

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
        return 1280, 720, 1920, 1080, 45
    return 768, 1344, 1080, 1920, 165


def llm_text(prompt: str, max_tokens: int = 1400) -> str:
    resp = requests.post(
        f"{BASE_URL}/@cf/meta/llama-3.1-8b-instruct",
        headers=HEADERS,
        json={"prompt": prompt, "max_tokens": max_tokens},
        timeout=120,
    )
    resp.raise_for_status()
    return resp.json().get("result", {}).get("response", "").strip()


def polish_scripts_for_retention(raw_script: str, lang: str, duration_sec: int):
    """Creates a punchy spoken script in target language + clean English reference script."""
    lang_label = LANG_NAMES.get(lang, "English")
    pacing_note = (
        "Keep it super snappy with an immediate 3-second hook and playful rhythm."
        if duration_sec <= 75
        else "Build a clear story arc (Hook -> Fun Problem -> Twist/Discovery -> Warm Takeaway) with engaging dialogue beats."
    )

    english_script = llm_text(
        "You are a top kids animation writer. Rewrite the story below into punchy, expressive, "
        f"easy-to-follow spoken English for kids. {pacing_note} "
        "Include occasional playful sound/action cues in words (like 'Whoosh!', 'Tap, tap!'). "
        f"Return ONLY the English story text:\n\n{raw_script}",
        max_tokens=1500,
    ) or raw_script

    if lang == "en":
        return english_script, english_script

    narration_script = llm_text(
        f"Translate and adapt this kids story into lively, natural, expressive {lang_label} "
        f"for a children's voiceover narrator. Keep the excitement and kid-friendly tone. "
        f"Return ONLY the {lang_label} text:\n\n{english_script}",
        max_tokens=1600,
    ) or raw_script

    return narration_script, english_script


def generate_audio(narration_text: str, lang: str, out_path: str):
    voice = VOICE_MAP.get(lang, "en-IN-NeerjaNeural")
    print(f"Generating voiceover ({voice})...")
    subprocess.run(
        ["edge-tts", "--text", narration_text, "--voice", voice, "--write-media", out_path],
        check=True,
    )


def mix_background_music(voice_path: str, music_path: str, mixed_out_path: str):
    if not os.path.exists(music_path):
        os.replace(voice_path, mixed_out_path)
        return
    print("Mixing soft background music under voiceover...")
    subprocess.run(
        [
            "ffmpeg", "-y",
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


def format_srt_time(seconds: float) -> str:
    seconds = max(0.0, seconds)
    hrs = int(seconds // 3600)
    mins = int((seconds % 3600) // 60)
    secs = int(seconds % 60)
    millis = int((seconds - int(seconds)) * 1000)
    return f"{hrs:02d}:{mins:02d}:{secs:02d},{millis:03d}"


def build_english_subtitles(audio_path: str, lang: str, english_ref_text: str, duration_sec: float, srt_path: str):
    print("Generating English-only subtitles...")
    english_words = []
    if lang == "en":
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
            timeout=120,
        )
        if resp.ok:
            english_words = resp.json().get("result", {}).get("words", [])

    if english_words:
        srt_lines = []
        chunk_size = 4
        idx = 1
        for i in range(0, len(english_words), chunk_size):
            group = english_words[i : i + chunk_size]
            phrase = " ".join(w.get("word", "").strip() for w in group if w.get("word", "").strip())
            if phrase:
                srt_lines.append(
                    f"{idx}\n{format_srt_time(group[0]['start'])} --> {format_srt_time(group[-1]['end'])}\n{phrase}\n"
                )
                idx += 1
        with open(srt_path, "w", encoding="utf-8") as f:
            f.write("\n".join(srt_lines))
        return

    words = [w for w in re.split(r"\s+", english_ref_text.strip()) if w] or ["Story", "time!"]
    chunks = [" ".join(words[i : i + 4]) for i in range(0, len(words), 4)]
    step = duration_sec / max(1, len(chunks))
    srt_lines = []
    for i, phrase in enumerate(chunks):
        start_t = i * step
        end_t = min(duration_sec, (i + 1) * step)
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
    aspect_hint = "vertical 9:16 portrait framing" if fmt == "vertical_9_16" else "widescreen 16:9 cinematic framing"
    print(f"Planning {num_scenes} high-retention scenes ({aspect_hint})...")
    prompt = (
        "You are a top children's 3D animation director competing with hits like Masha and the Bear and Cocomelon. "
        f"Main hero: {character_desc}. Sidekick/buddy: {sidekick_desc}. Framing: {aspect_hint}. "
        f"Break the story into {num_scenes} sequential visual shots IN ENGLISH. "
        "Rules:\n"
        "- Shot 1 must have a bold, surprising hook visual.\n"
        "- Shift character positions, sidekick reactions, and camera angles (close-up emotion vs. wide adventure shot) every shot.\n"
        "- Keep expressions lively and distinct from the previous shot.\n"
        f"Return ONLY a valid JSON array of {num_scenes} English strings. No markdown, no extra text.\n\n"
        f"Story:\n{english_script}"
    )
    try:
        raw = llm_text(prompt, max_tokens=1100)
        match = re.search(r"\[[\s\S]*\]", raw)
        if match:
            scenes = json.loads(match.group(0))
            if isinstance(scenes, list) and len(scenes) >= num_scenes:
                return [str(s).strip() for s in scenes[:num_scenes]]
    except Exception as exc:
        print(f"Scene planner fallback triggered: {exc}")
    return fallback_chunks(english_script, num_scenes)


def save_metadata(english_script: str, narration_script: str, fmt: str, lang: str, out_path: str):
    print("Generating titles, description, tags, and thumbnail prompt...")
    format_label = "Shorts / Reels (9:16)" if fmt == "vertical_9_16" else "Long-Form Video (16:9)"
    lang_label = LANG_NAMES.get(lang, "English")
    try:
        meta = llm_text(
            f"For a {format_label} kids 3D story narrated in {lang_label} with English subtitles, provide:\n"
            "1) 4 high-CTR kid-friendly titles\n"
            "2) A 2-line engaging description\n"
            "3) 10 relevant hashtags\n"
            "4) One vivid 3D thumbnail prompt with expressive faces and bright colors\n"
            f"Story:\n{english_script[:1200]}",
            max_tokens=500,
        )
    except Exception:
        meta = "Titles: Magical 3D Kids Story!\n#KidsStories #3DAnimation #Shorts"

    with open(out_path, "w", encoding="utf-8") as f:
        f.write(
            f"Format: {format_label}\n"
            f"Voice Language: {lang_label}\n"
            f"Subtitles: English\n\n"
            f"{meta}\n\n"
            f"--- SPOKEN NARRATION SCRIPT ---\n{narration_script}\n"
        )


def generate_image(prompt: str, width: int, height: int, out_path: str):
    print(f"Generating scene ({width}x{height}): {prompt[:65]}...")
    resp = requests.post(
        f"{BASE_URL}/@cf/black-forest-labs/flux-1-schnell",
        headers=HEADERS,
        json={"prompt": prompt, "width": width, "height": height, "steps": 4},
        timeout=120,
    )
    resp.raise_for_status()
    img_b64 = resp.json()["result"]["image"]
    with open(out_path, "wb") as f:
        f.write(base64.b64decode(img_b64))


def motion_filter(scene_idx: int, frames: int, out_w: int, out_h: int) -> str:
    mode = scene_idx % 4
    base = f"scale={out_w}:{out_h}:force_original_aspect_ratio=increase,crop={out_w}:{out_h},"
    if mode == 0:
        zp = f"zoompan=z='min(zoom+0.0014,1.24)':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d={frames}:s={out_w}x{out_h}:fps=25"
    elif mode == 1:
        zp = f"zoompan=z='if(eq(on,1),1.22,max(zoom-0.0014,1.0))':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d={frames}:s={out_w}x{out_h}:fps=25"
    elif mode == 2:
        zp = f"zoompan=z='1.16':x='min((iw-iw/zoom)*(on/{max(1, frames)}),iw-iw/zoom)':y='ih/2-(ih/zoom/2)':d={frames}:s={out_w}x{out_h}:fps=25"
    else:
        zp = f"zoompan=z='1.16':x='max((iw-iw/zoom)*(1-(on/{max(1, frames)})),0)':y='ih/2-(ih/zoom/2)':d={frames}:s={out_w}x{out_h}:fps=25"
    return base + zp


def main():
    os.makedirs("build", exist_ok=True)
    raw_voice_path = "build/raw_voice.mp3"
    audio_path = "build/voiceover.m4a"
    srt_path = "build/captions.srt"
    meta_path = "build/metadata.txt"
    music_path = "assets/bg_music.mp3"

    img_w, img_h, out_w, out_h, margin_v = get_dimensions(FORMAT_MODE)

    narration_script, english_script = polish_scripts_for_retention(SCRIPT_TEXT, LANGUAGE, DURATION_SEC)
    generate_audio(narration_script, LANGUAGE, raw_voice_path)
    mix_background_music(raw_voice_path, music_path, audio_path)
    save_metadata(english_script, narration_script, FORMAT_MODE, LANGUAGE, meta_path)

    probe = subprocess.check_output([
        "ffprobe", "-v", "error", "-show_entries", "format=duration",
        "-of", "default=noprint_wrappers=1:nokey=1", audio_path,
    ]).decode().strip()
    actual_duration = float(probe) if probe else float(DURATION_SEC)

    build_english_subtitles(audio_path, LANGUAGE, english_script, actual_duration, srt_path)

    num_scenes = max(1, math.ceil(actual_duration / SCENE_SEC))
    per_scene_dur = actual_duration / num_scenes
    scene_directions = plan_scenes_with_ai(english_script, CHARACTER_DESC, SIDEKICK_DESC, num_scenes, FORMAT_MODE)

    clip_paths = []
    for idx, direction in enumerate(scene_directions):
        img_file = f"build/scene_{idx:03d}.jpg"
        clip_file = f"build/clip_{idx:03d}.mp4"
        visual_prompt = (
            f"3D Pixar and Disney style kids animation still. Hero: {CHARACTER_DESC}. "
            f"Sidekick: {SIDEKICK_DESC}. Shot action & camera: {direction}. "
            "Expressive faces, lively character movement, bright cheerful colors, "
            "soft 3D lighting, clean kid-friendly composition, no text or watermarks."
        )
        generate_image(visual_prompt, img_file, img_w, img_h)

        frames = max(25, int(per_scene_dur * 25))
        subprocess.run([
            "ffmpeg", "-y", "-loop", "1", "-i", img_file,
            "-vf", motion_filter(idx, frames, out_w, out_h),
            "-t", f"{per_scene_dur:.2f}",
            "-c:v", "libx264", "-pix_fmt", "yuv420p", clip_file,
        ], check=True)
        clip_paths.append(clip_file)

    concat_list = "build/clips.txt"
    with open(concat_list, "w") as f:
        for cp in clip_paths:
            f.write(f"file '{os.path.abspath(cp)}'\n")

    print("Stitching video and burning English white-on-black subtitles...")
    font_size = 20 if FORMAT_MODE == "vertical_9_16" else 22
    subtitle_style = (
        f"FontName=DejaVu Sans,FontSize={font_size},Bold=1,"
        f"PrimaryColour=&H00FFFFFF,BackColour=&H80000000,"
        f"BorderStyle=3,Outline=1,Shadow=0,Alignment=2,MarginV={margin_v}"
    )
    subprocess.run([
        "ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", concat_list,
        "-i", audio_path,
        "-vf", f"subtitles={srt_path}:force_style='{subtitle_style}'",
        "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "192k", "-shortest",
        "final_video.mp4",
    ], check=True)
    print("Done! final_video.mp4 and build/metadata.txt created.")


if __name__ == "__main__":
    main()
