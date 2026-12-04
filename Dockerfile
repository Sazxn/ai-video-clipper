FROM python:3.11-slim

# Install FFmpeg, curl, unzip, and Deno (default JS runtime for yt-dlp)
RUN apt-get update && apt-get install -y ffmpeg curl unzip && rm -rf /var/lib/apt/lists/* && \
    curl -fsSL https://deno.land | DENO_INSTALL=/usr/local sh

WORKDIR /app

# Install Python packages, latest yt-dlp nightly, and PO Token provider plugin
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt && \
    pip install --no-cache-dir -U --pre yt-dlp bgutil-ytdlp-pot-provider

COPY . .

CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8000"]
