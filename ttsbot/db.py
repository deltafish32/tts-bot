"""사용자·서버 설정을 SQLite에 저장한다.

- 사용자 설정(목소리, 속도, 높낮이)은 모든 서버에 공통으로 적용한다.
- 서버 설정은 읽기 채널과 '한자만 있는 짧은 글'을 어느 언어로 읽을지.
모든 호출은 봇의 이벤트 루프 스레드에서만 한다 (작은 DB라 동기 호출로 충분).
"""
from __future__ import annotations

import json
import logging
import sqlite3
from dataclasses import dataclass, field
from pathlib import Path

from . import voices

log = logging.getLogger(__name__)

SCHEMA = """
CREATE TABLE IF NOT EXISTS user_settings (
    user_id   INTEGER PRIMARY KEY,
    ko_voice  TEXT,
    en_voice  TEXT,
    ja_voice  TEXT,
    zh_voice  TEXT,
    rate      INTEGER NOT NULL DEFAULT 0,   -- 말하기 속도, % (-50 ~ +100)
    pitch     INTEGER NOT NULL DEFAULT 0,   -- 높낮이, Hz (-50 ~ +50)
    updated_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE TABLE IF NOT EXISTS guild_settings (
    guild_id        INTEGER PRIMARY KEY,
    read_channel_id INTEGER,                -- /입장으로 지정된 채널 (봇이 들어가 있을 때만 읽음)
    han_lang        TEXT,
    tts_channel_id  INTEGER                 -- TTS 전용 채널 (글쓴이의 음성 채널로 자동 입장)
);
"""
VOICE_COLUMNS = {lang: f"{lang}_voice" for lang in voices.LANGS}
RATE_RANGE = (-50, 100)
PITCH_RANGE = (-50, 50)


@dataclass
class UserSettings:
    ko_voice: str | None = None
    overrides: dict[str, str | None] = field(default_factory=dict)  # en/ja/zh 직접 고른 목소리
    rate: int = 0
    pitch: int = 0

    def voice_for(self, lang: str, default_ko: str) -> str:
        ko = self.ko_voice if self.ko_voice and voices.is_known(self.ko_voice, "ko") else default_ko
        return voices.resolve(lang, ko, self.overrides)


class SettingsDB:
    def __init__(self, path: Path, default_han_lang: str = "ja"):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(path)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.executescript(SCHEMA)
        self._add_missing_columns()
        self.conn.commit()
        self.default_han_lang = default_han_lang
        self._migrate_json(path.parent / "read_channels.json")

    def _add_missing_columns(self) -> None:
        cols = {r["name"] for r in self.conn.execute("PRAGMA table_info(guild_settings)")}
        if "tts_channel_id" not in cols:
            self.conn.execute("ALTER TABLE guild_settings ADD COLUMN tts_channel_id INTEGER")

    def _migrate_json(self, legacy: Path) -> None:
        """예전 read_channels.json을 한 번 옮기고 이름을 바꿔 둔다."""
        if not legacy.exists():
            return
        data = json.loads(legacy.read_text(encoding="utf-8"))
        for guild_id, channel_id in data.items():
            self.set_read_channel(int(guild_id), int(channel_id))
        legacy.rename(legacy.with_suffix(".json.migrated"))
        log.info("읽기 채널 %d개를 SQLite로 옮김", len(data))

    def close(self) -> None:
        self.conn.close()

    # ── 사용자 ─────────────────────────────────────────────

    def get_user(self, user_id: int) -> UserSettings:
        row = self.conn.execute("SELECT * FROM user_settings WHERE user_id = ?", (user_id,)).fetchone()
        if row is None:
            return UserSettings()
        return UserSettings(
            ko_voice=row["ko_voice"],
            overrides={lang: row[col] for lang, col in VOICE_COLUMNS.items() if lang != "ko"},
            rate=row["rate"],
            pitch=row["pitch"],
        )

    def _upsert(self, user_id: int, column: str, value) -> None:
        # column은 아래 공개 메서드에서 정해진 값만 들어온다 (사용자 입력이 아님).
        self.conn.execute(
            f"INSERT INTO user_settings (user_id, {column}) VALUES (?, ?) "
            f"ON CONFLICT(user_id) DO UPDATE SET {column} = excluded.{column}, updated_at = datetime('now')",
            (user_id, value),
        )
        self.conn.commit()

    def set_voice(self, user_id: int, lang: str, voice_id: str | None) -> None:
        """voice_id=None이면 '자동'(한국어 목소리 성별을 따름)으로 돌린다."""
        if lang not in VOICE_COLUMNS:
            raise ValueError(f"지원하지 않는 언어: {lang}")
        if voice_id is not None and not voices.is_known(voice_id, lang):
            raise ValueError(f"{lang} 목소리가 아님: {voice_id}")
        self._upsert(user_id, VOICE_COLUMNS[lang], voice_id)

    def set_rate(self, user_id: int, rate: int) -> None:
        self._upsert(user_id, "rate", max(RATE_RANGE[0], min(RATE_RANGE[1], rate)))

    def set_pitch(self, user_id: int, pitch: int) -> None:
        self._upsert(user_id, "pitch", max(PITCH_RANGE[0], min(PITCH_RANGE[1], pitch)))

    def reset_user(self, user_id: int) -> None:
        self.conn.execute("DELETE FROM user_settings WHERE user_id = ?", (user_id,))
        self.conn.commit()

    # ── 서버 ───────────────────────────────────────────────

    def _guild_row(self, guild_id: int) -> sqlite3.Row | None:
        return self.conn.execute("SELECT * FROM guild_settings WHERE guild_id = ?", (guild_id,)).fetchone()

    def get_read_channel(self, guild_id: int) -> int | None:
        row = self._guild_row(guild_id)
        return row["read_channel_id"] if row else None

    def set_read_channel(self, guild_id: int, channel_id: int) -> None:
        self.conn.execute(
            "INSERT INTO guild_settings (guild_id, read_channel_id) VALUES (?, ?) "
            "ON CONFLICT(guild_id) DO UPDATE SET read_channel_id = excluded.read_channel_id",
            (guild_id, channel_id),
        )
        self.conn.commit()

    def get_tts_channel(self, guild_id: int) -> int | None:
        row = self._guild_row(guild_id)
        return row["tts_channel_id"] if row else None

    def set_tts_channel(self, guild_id: int, channel_id: int | None) -> None:
        self.conn.execute(
            "INSERT INTO guild_settings (guild_id, tts_channel_id) VALUES (?, ?) "
            "ON CONFLICT(guild_id) DO UPDATE SET tts_channel_id = excluded.tts_channel_id",
            (guild_id, channel_id),
        )
        self.conn.commit()

    def get_han_lang(self, guild_id: int) -> str:
        row = self._guild_row(guild_id)
        return (row["han_lang"] if row else None) or self.default_han_lang

    def set_han_lang(self, guild_id: int, lang: str) -> None:
        if lang not in ("ja", "zh"):
            raise ValueError(lang)
        self.conn.execute(
            "INSERT INTO guild_settings (guild_id, han_lang) VALUES (?, ?) "
            "ON CONFLICT(guild_id) DO UPDATE SET han_lang = excluded.han_lang",
            (guild_id, lang),
        )
        self.conn.commit()
