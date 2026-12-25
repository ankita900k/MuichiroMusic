FROM python:3.13-slim

<<<<<<< HEAD
=======
<<<<<<< HEAD
# Lower baseline RSS and let glibc return freed arenas on Render's 512 MB free tier.
ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONMALLOC=malloc \
    MALLOC_ARENA_MAX=2 \
    MALLOC_TRIM_THRESHOLD_=65536

RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        build-essential \
        ca-certificates \
        ffmpeg \
        fonts-dejavu-core \
        stockfish \
    && rm -rf /var/lib/apt/lists/*

=======
>>>>>>> c111f11 (initial commit)
RUN apt-get update \
    && apt-get install -y --no-install-recommends stockfish ffmpeg \
    && rm -rf /var/lib/apt/lists/*

ENV PATH="/usr/games:${PATH}"

<<<<<<< HEAD
=======
>>>>>>> 5124849b3df489ede78343a5be4b1988bb3ef803
>>>>>>> c111f11 (initial commit)
WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

<<<<<<< HEAD
CMD ["sh", "-c", "uvicorn webhook:app --host 0.0.0.0 --port $PORT"]
=======
<<<<<<< HEAD
CMD ["sh", "-c", "uvicorn webhook:app --host 0.0.0.0 --port $PORT --workers 1 --limit-concurrency 64"]
=======
CMD ["sh", "-c", "uvicorn webhook:app --host 0.0.0.0 --port $PORT"]
>>>>>>> 5124849b3df489ede78343a5be4b1988bb3ef803
>>>>>>> c111f11 (initial commit)
