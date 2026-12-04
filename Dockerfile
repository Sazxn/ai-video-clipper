FROM python:3.11-slim

# Install FFmpeg and Node.js (needed for yt-dlp YouTube player challenges)
RUN apt-get update && apt-get install -y ffmpeg nodejs && rm -rf /var/lib/apt/lists/*

WORKDIR /app

# Install Python packages and force latest yt-dlp nightly
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt && \
    pip install --no-cache-dir -U --pre yt-dlp

COPY . .

CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8000"]
