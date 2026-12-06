import base64
import math
import os
import re
import subprocess
import requests

ACCOUNT_ID = os.environ["CF_ACCOUNT_ID"]
API_TOKEN = os.environ["CF_API_TOKEN"]
DURATION_SEC = int(os.environ.get("DURATION_SEC", "240"))
SCENE_SEC = int(os.environ.get("SCENE_SEC", "15"))
SCRIPT_TEXT = os.environ["SCRIPT_TEXT"].strip()

HEADERS = {"Authorization": f"Bearer {API_TOKEN}"}
BASE_URL = f"https://api.cloudflare.com/client/v4/accounts/{ACCOUNT_ID}/ai/run"

def generate_audio(text: str, out_path: str):
    print("Generating voiceover audio via Cloudflare Workers AI...")
    resp = requests.post(
        f"{BASE_URL}/@cf/deepgram/aura-2-en",
        headers=HEADERS,
        json={"text": text, "speaker": "orion"},
        timeout=120
    )
    resp.raise_for_status()
    with open(out_path, "wb") as f:
        f.write(resp.content)

def generate_image(prompt: str, out_path: str):
    print(f"Generating scene image: {prompt[:60]}...")
    resp = requests.post(
        f"{BASE_URL}/@cf/black-forest-labs/flux-1-schnell",
        headers=HEADERS,
        json={"prompt": prompt, "steps": 4},
        timeout=120
    )
    resp.raise_for_status()
    data = resp.json()
    img_b64 = data["result"]["image"]
    with open(out_path, "wb") as f:
        f.write(base64.b64decode(img_b64))

def split_script_into_scenes(script: str, count: int):
    sentences = [s.strip() for s in re.split(r'(?<=[.!?])\s+', script) if s.strip()]
    if not sentences:
        return ["Cinematic atmospheric background, 4k digital art"] * count
    chunk_size = max(1, math.ceil(len(sentences) / count))
    chunks = [" ".join(sentences[i:i + chunk_size]) for i in range(0, len(sentences), chunk_size)]
    while len(chunks) < count:
        chunks.append(chunks[-1])
    return chunks[:count]

def main():
    os.makedirs("build", exist_ok=True)
    audio_path = "build/voiceover.mp3"
    generate_audio(SCRIPT_TEXT, audio_path)

    # Measure exact audio length with ffprobe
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
            f"Cinematic widescreen illustration representing: {text[:220]}. "
            "Dramatic lighting, crisp details, rich colors, no text or watermarks, 16:9."
        )
        generate_image(visual_prompt, img_file)

        # Create smooth zoom-in video clip for this scene
        frames = max(25, int(per_scene_dur * 25))
        subprocess.run([
            "ffmpeg", "-y", "-loop", "1", "-i", img_file,
            "-vf", f"scale=1920:1080:force_original_aspect_ratio=increase,crop=1920:1080,zoompan=z='min(zoom+0.0008,1.25)':d={frames}:s=1920x1080:fps=25",
            "-t", f"{per_scene_dur:.2f}",
            "-c:v", "libx264", "-pix_fmt", "yuv420p", clip_file
        ], check=True)
        clip_paths.append(clip_file)

    concat_list = "build/clips.txt"
    with open(concat_list, "w") as f:
        for cp in clip_paths:
            f.write(f"file '{os.path.abspath(cp)}'\n")

    print("Stitching final 1080p MP4 video...")
    subprocess.run([
        "ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", concat_list,
        "-i", audio_path,
        "-c:v", "copy", "-c:a", "aac", "-b:a", "192k", "-shortest",
        "final_video.mp4"
    ], check=True)
    print("Done! final_video.mp4 created successfully.")

if __name__ == "__main__":
    main()
