"""환경 변수(.env)에서 설정을 읽는다."""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

from . import voices

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")


def parse_guild_ids(*values: str) -> frozenset[int]:
    """쉼표·공백으로 나눈 서버 ID 목록을 합친다. 숫자가 아니면 시작하지 않는다."""
    ids: set[int] = set()
    for value in values:
        for part in value.replace(",", " ").split():
            if not part.isdigit():
                raise SystemExit(f"서버 ID는 숫자여야 합니다: {part}")
            ids.add(int(part))
    return frozenset(ids)


def _path(name: str, default: str) -> Path:
    p = Path(os.environ.get(name, default))
    return p if p.is_absolute() else ROOT / p


def _model(name: str, default: str) -> str:
    """hf:// 주소는 그대로, 폴더 경로는 프로젝트 폴더 기준 절대 경로로."""
    value = os.environ.get(name, "").strip() or default
    if value.startswith("hf://"):
        return value
    p = Path(value)
    return str(p if p.is_absolute() else ROOT / p)


@dataclass(frozen=True)
class Config:
    discord_token: str
    allowed_guild_ids: frozenset[int]  # 비어 있으면 모든 서버 허용 (명령어는 전역 등록)
    default_voice: str  # 목소리를 고르지 않은 사용자의 한국어 목소리
    han_default_lang: str  # 한자만 있는 짧은 글의 기본 언어 (서버별로 바꿀 수 있음)
    edge_timeout: float
    phonon_enabled: bool  # 로컬 Phonon을 한국어 목소리 선택지에 넣을지
    phonon_model: str  # 모델 폴더 경로 또는 hf://owner/name[@revision]
    phonon_threads: int
    phonon_voices_dir: Path  # 카탈로그 목소리 파일(<voice_id>.safetensors) 폴더
    max_chars: int
    max_queue: int
    ignore_prefix: str
    cache_dir: Path
    cache_max_chars: int
    cache_max_files: int
    data_dir: Path

    @classmethod
    def load(cls) -> "Config":
        token = os.environ.get("DISCORD_TOKEN", "").strip()
        # DEV_GUILD_ID는 예전 이름. 남아 있으면 목록에 합친다.
        guilds = parse_guild_ids(os.environ.get("ALLOWED_GUILD_IDS", ""), os.environ.get("DEV_GUILD_ID", ""))
        # EDGE_VOICE는 예전 이름. 남아 있으면 그대로 쓴다.
        default_voice = os.environ.get("DEFAULT_VOICE") or os.environ.get("EDGE_VOICE") or "ko-KR-SunHiNeural"
        if not voices.is_known(default_voice, "ko"):
            raise SystemExit(f"DEFAULT_VOICE는 한국어 목소리여야 합니다: {default_voice}")
        han = os.environ.get("HAN_DEFAULT_LANG", "ja").strip().lower()
        if han not in ("ja", "zh"):
            raise SystemExit(f"HAN_DEFAULT_LANG는 ja 또는 zh: {han}")
        return cls(
            discord_token=token,
            allowed_guild_ids=guilds,
            default_voice=default_voice,
            han_default_lang=han,
            edge_timeout=float(os.environ.get("EDGE_TIMEOUT", "10")),
            phonon_enabled=os.environ.get("PHONON_ENABLED", "false").strip().lower() in {"1", "true", "yes", "on"},
            phonon_model=_model("PHONON_MODEL", "models/phonon-40m-ko"),
            phonon_threads=int(os.environ.get("PHONON_THREADS", "2")),
            phonon_voices_dir=_path("PHONON_VOICES_DIR", "models/phonon-voices/voices"),
            max_chars=int(os.environ.get("MAX_CHARS", "200")),
            max_queue=int(os.environ.get("MAX_QUEUE", "30")),
            ignore_prefix=os.environ.get("IGNORE_PREFIX", ";"),
            cache_dir=_path("CACHE_DIR", "cache"),
            cache_max_chars=int(os.environ.get("CACHE_MAX_CHARS", "30")),
            cache_max_files=int(os.environ.get("CACHE_MAX_FILES", "1000")),
            data_dir=_path("DATA_DIR", "data"),
        )
