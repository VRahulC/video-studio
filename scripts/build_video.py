import base64
import math
import os
import re
import subprocess
import requests

ACCOUNT_ID = os.environ["CF_ACCOUNT_ID"]
API_TOKEN = os.environ["CF_API_TOKEN"]
DURATION_SEC = int(os.environ.get("DURATION_SEC", "60"))
SCENE_SEC = int(os.environ.get("SCENE_SEC", "5"))
SCRIPT_TEXT = os.environ["SCRIPT_TEXT"].strip()
CHARACTER_DESC = os.environ.get("CHARACTER_DESC", "a cute curious young boy with big expressive eyes and a bright yellow hoodie").strip()

HEADERS = {"Authorization": f"Bearer {API_TOKEN}"}
BASE_URL = f"https://api.cloudflare.com/client/v4/accounts/{ACCOUNT_ID}/ai/run"

def generate_audio(text: str, out_path: str):
    print("Generating warm storyteller voiceover...")
    resp = requests.post(
        f"{BASE_URL}/@cf/deepgram/aura-2-en",
        headers=HEADERS,
        json={"text": text, "speaker": "luna"},
        timeout=120
    )
    resp.raise_for_status()
    with open(out_path, "wb") as f:
        f.write(resp.content)

def format_srt_time(seconds: float) -> str:
    hrs = int(seconds // 3600)
    mins = int((seconds % 3600) // 60)
    secs = int(seconds % 60)
    millis = int((seconds - int(seconds)) * 1000)
    return f"{hrs:02d}:{mins:02d}:{secs:02d},{millis:03d}"

def generate_subtitles(audio_path: str, srt_path: str):
    print("Transcribing audio for auto-synced kids subtitles...")
    with open(audio_path, "rb") as f:
        audio_bytes = f.read()

    resp = requests.post(
        f"{BASE_URL}/@cf/openai/whisper",
        headers={"Authorization": f"Bearer {API_TOKEN}", "Content-Type": "application/octet-stream"},
        data=audio_bytes,
        timeout=120
    )
    resp.raise_for_status()
    result = resp.json().get("result", {})
    words = result.get("words", [])

    # Group into short 4-word chunks so kids can read easily
    srt_lines = []
    chunk_size = 4
    idx = 1
    for i in range(0, len(words), chunk_size):
        group = words[i:i + chunk_size]
        start_t = format_srt_time(group[0]["start"])
        end_t = format_srt_time(group[-1]["end"])
        phrase = " ".join(w["word"].strip() for w in group)
        srt_lines.append(f"{idx}\n{start_t} --> {end_t}\n{phrase}\n")
        idx += 1

    with open(srt_path, "w", encoding="utf-8") as f:
        f.write("\n".join(srt_lines))

def generate_image(prompt: str, out_path: str):
    print(f"Generating 3D animated scene: {prompt[:65]}...")
    resp = requests.post(
        f"{BASE_URL}/@cf/black-forest-labs/flux-1-schnell",
        headers=HEADERS,
        json={"prompt": prompt, "steps": 4},
        timeout=120
    )
    resp.raise_for_status()
    img_b64 = resp.json()["result"]["image"]
    with open(out_path, "wb") as f:
        f.write(base64.b64decode(img_b64))

def split_script_into_scenes(script: str, count: int):
    # Split by sentences or commas so scenes change often
    parts = [s.strip() for s in re.split(r'(?<=[.!?,])\s+', script) if s.strip()]
    if not parts:
        return ["magical colorful forest adventure"] * count
    chunk_size = max(1, math.ceil(len(parts) / count))
    chunks = [" ".join(parts[i:i + chunk_size]) for i in range(0, len(parts), chunk_size)]
    while len(chunks) < count:
        chunks.append(chunks[-1])
    return chunks[:count]

def main():
    os.makedirs("build", exist_ok=True)
    audio_path = "build/voiceover.mp3"
    srt_path = "build/captions.srt"

    generate_audio(SCRIPT_TEXT, audio_path)
    generate_subtitles(audio_path, srt_path)

    probe = subprocess.check_output([
        "ffprobe", "-v", "error", "-show_entries", "format=duration",
        "-of", "default=noprint_wrappers=1:nokey=1", audio_path
    ]).decode().strip()
    actual_duration = float(probe) if probe else float(DURATION_SEC)

    num_scenes = max(1, math.ceil(actual_duration / SCENE_SEC))
    per_scene_dur = actual_duration / num_scenes
    scene_texts = split_script_into_scenes(SCRIPT_TEXT, num_scenes)

    clip_paths = []
    for idx, text in enumerate(scene_texts):
        img_file = f"build/scene_{idx:03d}.jpg"
        clip_file = f"build/clip_{idx:03d}.mp4"
        visual_prompt = (
            f"3D Pixar and Disney animation movie still, featuring {CHARACTER_DESC}. "
            f"Scene action: {text[:180]}. Vibrant saturated colors, soft cinematic studio lighting, "
            "cute expressive characters, ultra detailed 3D render, kid-friendly, no text or watermarks."
        )
        generate_image(visual_prompt, img_file)

        frames = max(25, int(per_scene_dur * 25))
        subprocess.run([
            "ffmpeg", "-y", "-loop", "1", "-i", img_file,
            "-vf", f"scale=1920:1080:force_original_aspect_ratio=increase,crop=1920:1080,zoompan=z='min(zoom+0.0012,1.25)':d={frames}:s=1920x1080:fps=25",
            "-t", f"{per_scene_dur:.2f}",
            "-c:v", "libx264", "-pix_fmt", "yuv420p", clip_file
        ], check=True)
        clip_paths.append(clip_file)

    concat_list = "build/clips.txt"
    with open(concat_list, "w") as f:
        for cp in clip_paths:
            f.write(f"file '{os.path.abspath(cp)}'\n")

    print("Stitching video and burning bold kids subtitles...")
    subtitle_style = (
        "FontName=DejaVu Sans,FontSize=24,Bold=1,PrimaryColour=&H0000FFFF,"
        "OutlineColour=&H00000000,BorderStyle=1,Outline=3,Shadow=2,Alignment=2,MarginV=45"
    )
    subprocess.run([
        "ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", concat_list,
        "-i", audio_path,
        "-vf", f"subtitles={srt_path}:force_style='{subtitle_style}'",
        "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "192k", "-shortest",
        "final_video.mp4"
    ], check=True)
    print("Done! Kids animated story created successfully.")

if __name__ == "__main__":
    main()
