import os
import json
import shutil
import subprocess
import uuid
from fastapi import FastAPI, HTTPException, UploadFile, File, Form
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
import yt_dlp
from faster_whisper import WhisperModel
from google import genai

app = FastAPI()

OUTPUT_DIR = "clips"
TEMP_DIR = "temp_downloads"
os.makedirs(OUTPUT_DIR, exist_ok=True)
os.makedirs(TEMP_DIR, exist_ok=True)
app.mount("/clips", StaticFiles(directory=OUTPUT_DIR), name="clips")

# Fast, lightweight Whisper model
whisper_model = WhisperModel("tiny", device="cpu", compute_type="int8")
ai_client = genai.Client(api_key=os.environ.get("GEMINI_API_KEY"))

class ClipRequest(BaseModel):
    url: str
    vertical_crop: bool = True

@app.get("/")
def serve_home():
    return FileResponse("index.html")

def download_video(url: str, job_id: str) -> str:
    output_path = os.path.join(TEMP_DIR, f"{job_id}.mp4")
    ydl_opts = {
        "format": "bestvideo[height<=720][ext=mp4]+bestaudio[ext=m4a]/best[height<=720][ext=mp4]/best",
        "outtmpl": output_path,
        "quiet": True,
    }
    with yt_dlp.YoutubeDL(ydl_opts) as ydl:
        ydl.download([url])
    return output_path

def transcribe_video(video_path: str) -> str:
    segments, _ = whisper_model.transcribe(video_path, beam_size=1, vad_filter=True)
    return "\n".join([f"[{s.start:.2f} -> {s.end:.2f}] {s.text}" for s in segments])

def find_highlights(transcript: str) -> list:
    prompt = f"""
    Analyze the following timestamped video transcript and identify the 3 most engaging, standalone segments suitable for short-form social media clips (15 to 60 seconds each).
    Return ONLY a valid JSON array with objects containing: "title", "start" (float in seconds), and "end" (float in seconds).
    
    Transcript:
    {transcript}
    """
    response = ai_client.models.generate_content(
        model="gemini-2.5-flash",
        contents=prompt,
    )
    raw_text = response.text.strip().removeprefix("```json").removesuffix("```").strip()
    return json.loads(raw_text)

def cut_clip(input_path: str, start: float, end: float, output_path: str, vertical: bool):
    duration = end - start
    cmd = ["ffmpeg", "-y", "-ss", str(start), "-i", input_path, "-t", str(duration)]
    if vertical:
        cmd.extend(["-vf", "crop=ih*(9/16):ih"])
    cmd.extend([
        "-c:v", "libx264", "-preset", "ultrafast", "-crf", "24",
        "-c:a", "aac", "-b:a", "128k",
        output_path
    ])
    subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True)

def process_pipeline(video_path: str, job_id: str, vertical_crop: bool) -> list:
    transcript = transcribe_video(video_path)
    highlights = find_highlights(transcript)
    results = []
    for idx, clip in enumerate(highlights):
        clip_filename = f"{job_id}_clip_{idx+1}.mp4"
        clip_filepath = os.path.join(OUTPUT_DIR, clip_filename)
        cut_clip(video_path, clip["start"], clip["end"], clip_filepath, vertical_crop)
        results.append({
            "title": clip["title"],
            "start": clip["start"],
            "end": clip["end"],
            "download_url": f"/clips/{clip_filename}"
        })
    if os.path.exists(video_path):
        os.remove(video_path)
    return results

@app.post("/api/generate-clips")
def generate_clips(req: ClipRequest):
    job_id = str(uuid.uuid4())
    try:
        video_path = download_video(req.url, job_id)
        clips = process_pipeline(video_path, job_id, req.vertical_crop)
        return {"status": "success", "clips": clips}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@app.post("/api/upload-clip")
async def upload_and_clip(file: UploadFile = File(...), vertical_crop: bool = Form(True)):
    job_id = str(uuid.uuid4())
    video_path = os.path.join(TEMP_DIR, f"{job_id}_{file.filename}")
    try:
        with open(video_path, "wb") as buffer:
            shutil.copyfileobj(file.file, buffer)
        clips = process_pipeline(video_path, job_id, vertical_crop)
        return {"status": "success", "clips": clips}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))
