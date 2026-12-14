FROM python:3.11-slim@sha256:7032841967d07aa3353905945dc186901c89b6b319c61425f4439f677a4a8a34 AS packages
ENV PYTHONUNBUFFERED=1 PIP_DISABLE_PIP_VERSION_CHECK=1 OTO_DATA_DIR=/data OTO_MODEL_DIR=/app/models OTO_CPU_THREADS=2 HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1
WORKDIR /app
RUN apt-get update && apt-get install -y --no-install-recommends libgomp1 && rm -rf /var/lib/apt/lists/*
COPY requirements.txt .
RUN pip install --no-cache-dir torch==2.15.0+cpu --index-url https://download.pytorch.org/whl/cpu && pip install --no-cache-dir -r requirements.txt

FROM packages AS runtime
ENV OTO_DATA=/data OTO_MODELS=/models OMP_NUM_THREADS=2 MKL_NUM_THREADS=2 TOKENIZERS_PARALLELISM=false PYTHONDONTWRITEBYTECODE=1
RUN useradd --uid 10001 --create-home oto && mkdir /data && chown oto:oto /data
COPY models.lock.json ./
COPY scripts/models.py ./scripts/
COPY models /models
RUN python scripts/models.py --offline --target /models
COPY app ./app
COPY scripts/configure_samples.py ./scripts/
RUN python scripts/configure_samples.py
COPY tests ./tests
USER 10001
EXPOSE 8000
HEALTHCHECK --interval=20s --timeout=4s --start-period=120s --retries=3 CMD python -c "import urllib.request as u;u.urlopen('http://127.0.0.1:8000/health', timeout=3)"
CMD ["python","-m","uvicorn","app.main:app","--host","0.0.0.0","--port","8000","--workers","1","--no-access-log","--no-proxy-headers"]
