# 디스코드 TTS 봇 이미지
#   기본(Edge TTS만):       docker compose build
#   로컬 MeloTTS 포함:       WITH_MELO=true docker compose build   (+ .env에 MELO_ENABLED=true)
# MeloTTS를 넣으면 이미지가 수 GB로 커지고 실행 중 RAM을 약 2.5GB 더 쓴다.
FROM python:3.11-slim-trixie

ARG WITH_MELO=false
ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

# ffmpeg: 음성 파일 → 디스코드 PCM 변환, libopus0: 디스코드 음성 인코딩
# MeloTTS 의존성 중 일부는 소스에서 빌드되므로 그때만 컴파일러와 git을 넣는다.
RUN apt-get update \
 && apt-get install -y --no-install-recommends ffmpeg libopus0 tzdata \
 && if [ "$WITH_MELO" = "true" ]; then apt-get install -y --no-install-recommends git build-essential; fi \
 && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY requirements.txt requirements-melo.txt ./
RUN pip install -r requirements.txt \
 && if [ "$WITH_MELO" = "true" ]; then \
        pip install -r requirements-melo.txt && python -m unidic download; \
    fi

COPY ttsbot ./ttsbot

# 볼륨(data, cache)과 MeloTTS 모델 캐시를 쓰는 일반 사용자. 호스트 쪽 폴더도 uid 1000이 쓸 수 있어야 한다.
RUN useradd --uid 1000 --create-home bot \
 && mkdir -p /app/data /app/cache /home/bot/.cache/huggingface \
 && chown -R bot:bot /app/data /app/cache /home/bot/.cache
USER bot

CMD ["python", "-m", "ttsbot"]
