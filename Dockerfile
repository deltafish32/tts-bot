# 디스코드 TTS 봇 이미지: docker compose build
# 로컬 Phonon 모델은 이미지에 넣지 않고 ./models를 읽기 전용으로 붙인다 (README의 '로컬 목소리' 참고).
FROM python:3.11-slim-trixie

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

# ffmpeg: 음성 파일 → 디스코드 PCM 변환과 Phonon 속도·높낮이 조절, libopus0: 디스코드 음성 인코딩
RUN apt-get update \
 && apt-get install -y --no-install-recommends ffmpeg libopus0 tzdata \
 && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY requirements.txt ./
RUN pip install -r requirements.txt

COPY ttsbot ./ttsbot

# 볼륨(data, cache)을 쓰는 일반 사용자. 호스트 쪽 폴더도 uid 1000이 쓸 수 있어야 한다.
RUN useradd --uid 1000 --create-home bot \
 && mkdir -p /app/data /app/cache /app/models \
 && chown -R bot:bot /app/data /app/cache
USER bot

CMD ["python", "-m", "ttsbot"]
