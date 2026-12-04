import os
import json
import subprocess
import tempfile
import uuid
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from typing import List
import yt_dlp
from faster_whisper import WhisperModel
from google import genai

app = FastAPI()

OUTPUT_DIR = "clips"
os.makedirs(OUTPUT_DIR, exist_ok=True)
app.mount("/clips", StaticFiles(directory=OUTPUT_DIR), name="clips")

whisper_model = WhisperModel("base", device="cpu", compute_type="int8")
gemini_api_key = os.environ.get("GEMINI_API_KEY")
ai_client = genai.Client(api_key=gemini_api_key) if gemini_api_key else None

class ProcessingError(Exception):
    pass

class ClipRequest(BaseModel):
    url: str
    vertical_crop: bool = True

class Highlight(BaseModel):
    title: str = Field(min_length=1)
    start: float = Field(ge=0)
    end: float = Field(gt=0)

# Serve the frontend website at the root URL
@app.get("/")
def serve_home():
    return FileResponse("index.html")

def download_video(url: str, job_id: str) -> str:
    output_path = os.path.join(tempfile.gettempdir(), f"{job_id}.mp4")
    
    ydl_opts = {
        "format": "bestvideo[ext=mp4]+bestaudio[ext=m4a]/best[ext=mp4]/best",
        "outtmpl": output_path,
        "quiet": False,
        "extractor_args": {
            "youtube": {
                "player_client": ["tv", "mweb", "web"],
            }
        },
    }

    cookie_path = "/app/cookies.txt"
    if os.path.exists(cookie_path):
        ydl_opts["cookiefile"] = cookie_path

    try:
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            ydl.download([url])
    except yt_dlp.utils.DownloadError as exc:
        raise ProcessingError(f"Download failed: {str(exc)}") from exc
        
    return output_path

def transcribe_video(video_path: str) -> str:
    segments, _ = whisper_model.transcribe(video_path)
    return "\n".join([f"[{s.start:.2f} -> {s.end:.2f}] {s.text}" for s in segments])

def find_highlights(transcript: str) -> list:
    if ai_client is None:
        raise ProcessingError("AI video analysis is not configured")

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
    raw_text = response.text.strip()
    if raw_text.startswith("```"):
        raw_text = raw_text.split("\n", 1)[-1]
        if raw_text.rstrip().endswith("```"):
            raw_text = raw_text.rstrip()[:-3]

    try:
        highlights = json.loads(raw_text)
    except json.JSONDecodeError as exc:
        raise ProcessingError("AI video analysis returned invalid data") from exc

    if not isinstance(highlights, list):
        raise ProcessingError("AI video analysis returned invalid data")

    validated: List[Highlight] = []
    for item in highlights:
        try:
            if hasattr(Highlight, "model_validate"):
                highlight = Highlight.model_validate(item)
            else:
                highlight = Highlight(**item)
        except Exception as exc:
            raise ProcessingError("AI video analysis returned an invalid clip") from exc

        duration = highlight.end - highlight.start
        if duration < 15 or duration > 60:
            raise ProcessingError("AI video analysis returned an invalid clip duration")
        validated.append(highlight)

    if not validated:
        raise ProcessingError("AI video analysis did not identify any clips")
    return [highlight.model_dump() if hasattr(highlight, "model_dump") else highlight.dict() for highlight in validated]

def cut_clip(input_path: str, start: float, end: float, output_path: str, vertical: bool):
    duration = end - start
    cmd = ["ffmpeg", "-y", "-ss", str(start), "-i", input_path, "-t", str(duration)]
    if vertical:
        cmd.extend(["-vf", "scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,setsar=1"])
    cmd.extend(["-c:v", "libx264", "-preset", "fast", "-crf", "23", "-c:a", "aac", "-b:a", "128k", output_path])
    subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True)

@app.post("/api/generate-clips")
def generate_clips(req: ClipRequest):
    job_id = str(uuid.uuid4())
    video_path = None
    try:
        video_path = download_video(req.url, job_id)
        transcript = transcribe_video(video_path)
        highlights = find_highlights(transcript)
        results = []
        for idx, clip in enumerate(highlights):
            clip_filename = f"{job_id}_clip_{idx+1}.mp4"
            clip_filepath = os.path.join(OUTPUT_DIR, clip_filename)
            cut_clip(video_path, clip["start"], clip["end"], clip_filepath, req.vertical_crop)
            results.append({
                "title": clip["title"],
                "start": clip["start"],
                "end": clip["end"],
                "download_url": f"/clips/{clip_filename}"
            })
        return {"status": "success", "clips": results}
    except ProcessingError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    except subprocess.CalledProcessError as exc:
        raise HTTPException(status_code=500, detail="A clip could not be generated") from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail="Video processing failed") from exc
    finally:
        if video_path and os.path.exists(video_path):
            os.remove(video_path)
