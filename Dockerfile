FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 HF_HOME=/models
WORKDIR /srv

COPY requirements.txt .
RUN pip install -r requirements.txt

# Bake the Whisper model into the image so the first request is fast and the
# container does not need to download anything at runtime.
ARG WHISPER_MODEL=small
ENV WHISPER_MODEL=${WHISPER_MODEL}
RUN python -c "from faster_whisper import WhisperModel; WhisperModel('${WHISPER_MODEL}', device='cpu', compute_type='int8')"

COPY app ./app

ENV STT_PRELOAD=1 DATABASE_URL=sqlite:///data/app.db
EXPOSE 8000
# Most PaaS providers inject $PORT; fall back to 8000 locally.
CMD ["sh", "-c", "uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000}"]
