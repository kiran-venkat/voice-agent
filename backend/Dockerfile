# LiveKit Cloud hosted agent (the voice worker in backend/agent.py). Build context: backend/
# (`lk agent create backend` / `lk agent deploy backend`); backend/.dockerignore trims it. The API runs on Vercel and the frontend on Vercel, so
# neither is in this image. See docs/deploy.md.
#
# Secrets (DEEPGRAM_API_KEY, GOOGLE_API_KEY, ANTHROPIC_API_KEY, DATABASE_URL, DEMO_*) are set as
# LiveKit Cloud agent secrets. LIVEKIT_URL / LIVEKIT_API_KEY / LIVEKIT_API_SECRET are injected
# by LiveKit Cloud at runtime and must not be set here.
FROM python:3.13-slim

ENV PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PYTHONPATH=/app/backend \
    HF_HOME=/app/.cache/huggingface \
    EMBEDDING_CACHE_DIR=/app/.cache/fastembed

RUN apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --create-home --uid 10001 appuser

WORKDIR /app

COPY requirements.txt backend/requirements.txt
RUN pip install -r backend/requirements.txt

COPY . backend/

# Bake model weights into the image so a cold start doesn't download them: the turn-detector
# and Silero files (download-files) and the fastembed embedding model. config.Settings needs
# LiveKit values at import time; these placeholders exist only for this build step.
RUN export LIVEKIT_URL=ws://build LIVEKIT_API_KEY=build LIVEKIT_API_SECRET=build \
    && python backend/agent.py download-files \
    && python -c "from knowledge.embeddings import get_model, embed_query; get_model(); embed_query('warm up')" \
    && chown -R appuser:appuser /app

USER appuser

CMD ["python", "backend/agent.py", "start"]
