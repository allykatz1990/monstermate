# Small image: Python, the app, and ffmpeg for the time lapse videos.
# ffmpeg comes from the imageio-ffmpeg package (one ready-made program, for both
# Raspberry Pi and PC) instead of Debian's, which pulls in several hundred MB.
FROM python:3.13-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir --only-binary=:all: -r requirements.txt
COPY app ./app
# PORT comes from .env through docker-compose.yml.
CMD ["sh", "-c", "exec uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8095} --log-level warning"]
