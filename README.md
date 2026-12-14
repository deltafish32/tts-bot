# tts-bot

디스코드 텍스트 채널의 메시지를 음성 채널에서 읽어 주는 한국어 TTS 봇입니다.
기본 엔진은 [edge-tts](https://github.com/rany2/edge-tts)(Microsoft Edge 온라인 음성)이고, 원하면 인터넷 없이 도는 로컬 [Phonon](https://huggingface.co/gradium/phonon-40m-ko)(`gradium/phonon-40m-ko`) 목소리를 함께 쓸 수 있습니다.

## 기능

- 한국어·영어·일본어·중국어가 섞인 문장을 언어별로 나눠 각 언어 목소리로 읽기
- 사용자마다 목소리·속도·높낮이 설정 (SQLite에 저장)
- TTS 전용 채널: 음성 채널에 있는 사람이 그 채널에 글을 쓰면 자동으로 입장
- 음성 채널이 비면 자동 퇴장
- 짧은 문장 음성 캐시
- 허용한 서버에서만 동작 (목록에 없는 서버에서는 자동으로 나감)

## 명령어

| 명령 | 설명 |
| --- | --- |
| `/입장` | 내 음성 채널에 들어와 이 채널의 메시지를 읽습니다 |
| `/퇴장` | 음성 채널에서 나갑니다 |
| `/건너뛰기` | 지금 읽는 문장을 건너뜁니다 |
| `/정지` | 대기 중인 메시지를 모두 버립니다 |
| `/목소리` | 내 메시지를 읽을 한국어 목소리를 고릅니다 |
| `/외국어목소리` | 영어·일본어·중국어 목소리를 따로 고릅니다 |
| `/속도`, `/높낮이` | 읽는 속도와 목소리 높낮이를 바꿉니다 |
| `/내설정`, `/설정초기화` | 내 설정을 보거나 기본값으로 돌립니다 |
| `/tts채널` | 이 채널을 TTS 전용 채널로 정하거나 해제합니다 (서버 관리 권한) |
| `/한자읽기` | 한자만 있는 짧은 글을 일본어/중국어 중 무엇으로 읽을지 정합니다 (서버 관리 권한) |

`IGNORE_PREFIX`(기본 `;`)로 시작하는 메시지는 읽지 않습니다.

## 준비

1. [Discord Developer Portal](https://discord.com/developers/applications)에서 애플리케이션과 봇을 만들고 토큰을 발급합니다.
2. **Bot → Privileged Gateway Intents**에서 **Message Content Intent**를 켭니다.
3. **OAuth2 → URL Generator**에서 `bot`, `applications.commands` 범위와 채널 보기·연결·말하기 권한으로 초대 링크를 만들어 서버에 초대합니다.
4. 설정 파일을 만듭니다.

   ```bash
   cp .env.example .env
   ```

   `.env`에 `DISCORD_TOKEN`과 `ALLOWED_GUILD_IDS`를 채웁니다. 나머지 항목은 `.env.example`의 주석을 참고하세요.

> `.env`에는 봇 토큰이 들어 있습니다. 절대 커밋하거나 공유하지 마세요. 토큰이 노출되면 Developer Portal에서 바로 재발급하세요.

## 실행

### Docker (권장)

```bash
docker compose up -d --build
```

로그는 `docker compose logs -f`로 봅니다. 설정은 `./data`, 음성 캐시는 `./cache`에 저장되며 컨테이너는 uid 1000으로 돌아가므로 두 폴더에 쓰기 권한이 있어야 합니다.

로컬 Phonon 목소리를 쓰려면 아래 [로컬 목소리](#로컬-목소리-phonon)를 먼저 따라 합니다. 모델은 이미지에 넣지 않고 `./models`를 읽기 전용으로 붙입니다.

### 직접 실행

Python 3.11, ffmpeg, libopus가 필요합니다.

```bash
python3.11 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/python -m ttsbot
```

## 로컬 목소리 (Phonon)

`/목소리`에 로컬 목소리 7개를 추가합니다: 모델 기본 목소리 '포논'과 [gradium/phonon-voices](https://huggingface.co/gradium/phonon-voices) 카탈로그의 예린·미진·혜선(여), 현우·진우·경민(남). 인터넷 없이 돌고, i3-N300(4코어)에서 짧은 문장을 0.4초 안팎에 합성하며 RAM을 약 350MB 더 씁니다. 속도·높낮이 설정은 합성 뒤 FFmpeg로 적용합니다. 실패하면 성별이 같은 Edge 목소리(선희·인준)로 대신 읽습니다.

1. [모델 페이지](https://huggingface.co/gradium/phonon-40m-ko)에서 로그인하고 약관에 동의합니다. 모델 라이선스는 **CC BY-NC 4.0(비상업)** 입니다.
2. 이 서버에서 `hf auth login`(Read 토큰)으로 로그인한 뒤 모델 파일 4개(약 75MB)와 목소리 파일 6개(각 256KB)를 받습니다. `hf`는 `pip install huggingface_hub`로 설치합니다. 목소리 카탈로그는 Apache-2.0입니다.

   ```bash
   hf download gradium/phonon-40m-ko model.q8.gguf default-voice.safetensors tokenizer.json config.json \
     --revision 465cbb073b089036a411a2b4884be569ef59cc3d --local-dir models/phonon-40m-ko
   hf download gradium/phonon-voices \
     voices/m53CDWnTOObw46D8.safetensors voices/H0WjBRkRqKpzxPh5.safetensors voices/HCTEsoihszkrGi2w.safetensors \
     voices/6IV9sp4Tw1mEQxLL.safetensors voices/aQtjZAz2UFAnBlsT.safetensors voices/QXVwBfAKlTCQJyrp.safetensors \
     --revision a0637bef1714e5a42545a52932fedd71ed9ed522 --local-dir models/phonon-voices
   ```

   목소리 파일이 없으면 그 목소리만 Edge로 대신 읽습니다.

3. `.env`에 `PHONON_ENABLED=true`를 넣고 봇을 다시 시작합니다.

리눅스 x86_64용 `ptts` 패키지는 AVX2·FMA·F16C를 지원하는 CPU에서만 돌아갑니다.

## 테스트

```bash
.venv/bin/pip install pytest
.venv/bin/python -m pytest
```

`scripts/bench_phonon.py`는 Phonon 합성 속도와 메모리를 잽니다.

## 참고

- edge-tts는 Microsoft의 비공식 API를 씁니다. Microsoft 쪽 변경으로 동작이 멈출 수 있고, 그때는 `edge-tts` 패키지를 최신으로 올려야 합니다. 이용은 각자의 판단과 책임입니다.
- `davey`는 0.1.x로 고정되어 있습니다. 0.2.0에서는 디스코드 음성 암호화(DAVE) 세션이 준비되지 않아 소리가 나지 않습니다.

## 라이선스

[MIT](LICENSE). 의존 패키지는 각자의 라이선스를 따릅니다 (edge-tts: LGPL-3.0, ptts: MIT/Apache-2.0, discord.py: MIT). 로컬 Phonon 모델(`gradium/phonon-40m-ko`)은 CC BY-NC 4.0이라 상업적으로 쓸 수 없습니다. 목소리 카탈로그(`gradium/phonon-voices`)는 Apache-2.0입니다.
