FROM python:3.11-slim

# Copy official Deno binary directly (no curl/unzip needed)
COPY --from=denoland/deno:bin /deno /usr/local/bin/deno

# Install FFmpeg
RUN apt-get update && apt-get install -y ffmpeg && rm -rf /var/lib/apt/lists/*

WORKDIR /app

# Install Python packages, latest yt-dlp nightly, and PO Token provider plugin
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt && \
    pip install --no-cache-dir -U --pre yt-dlp bgutil-ytdlp-pot-provider

COPY . .

CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8000"]
