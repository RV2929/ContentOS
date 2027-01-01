# ContentOS — Mac-free Linux image for Railway and other container hosts.
FROM python:3.12-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    DATA_DIR=/data \
    CLIPS_BASE_DIR=/data/clips \
    DOWNLOADS_DIR=/data/downloads \
    TRANSCRIBER=faster-whisper \
    WHISPER_COMPUTE_TYPE=int8 \
    NODE_ENV=production \
    DENO_INSTALL=/usr/local

RUN apt-get update && apt-get install -y --no-install-recommends \
        bash \
        ca-certificates \
        curl \
        ffmpeg \
        tesseract-ocr \
        fonts-dejavu-core \
        fonts-liberation \
        fonts-noto-color-emoji \
        git \
        libgl1 \
        libglib2.0-0 \
        libsndfile1 \
        unzip \
    && curl -fsSL https://deb.nodesource.com/setup_22.x | bash - \
    && apt-get install -y --no-install-recommends nodejs \
    && curl -fsSL https://deno.land/install.sh | sh -s -- -y \
    && deno --version \
    && node --version \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir -r /app/requirements.txt \
    && yt-dlp --version \
    && python3 -c "import yt_dlp_ejs; print('yt-dlp-ejs', getattr(yt_dlp_ejs, '__version__', 'installed'))" \
    && python3 -c "import av, cv2; major=int(av.__version__.split('.')[0]); assert 11 <= major < 19, av.__version__; assert hasattr(cv2, 'CascadeClassifier'), cv2.__version__; print('av', av.__version__, '| opencv', cv2.__version__)"

COPY dashboard/package.json /app/dashboard/package.json
RUN cd /app/dashboard && npm install --omit=dev

COPY . /app
RUN chmod +x /app/run.sh /app/start.sh /app/retry_failed_youtube.sh /app/retry_failed_instagram.sh \
    && mkdir -p /data/clips/podcast /data/clips/football /data/clips/streamers /data/clips/tiktok /data/downloads /data/downloads/tiktok \
        /app/dashboard/public/thumbnails

EXPOSE 3000

CMD ["/app/start.sh"]
