import json

import pytest

from ttsbot import voices
from ttsbot.db import SettingsDB

DEFAULT = "ko-KR-SunHiNeural"


def test_foreign_voices_follow_korean_voice_gender(tmp_path):
    db = SettingsDB(tmp_path / "s.db")
    s = db.get_user(1)
    assert s.voice_for("ko", DEFAULT) == "ko-KR-SunHiNeural"
    assert s.voice_for("en", DEFAULT) == "en-US-AvaMultilingualNeural"
    assert s.voice_for("ja", DEFAULT) == "ja-JP-NanamiNeural"

    db.set_voice(1, "ko", "ko-KR-InJoonNeural")
    s = db.get_user(1)
    assert s.voice_for("ko", DEFAULT) == "ko-KR-InJoonNeural"
    assert s.voice_for("en", DEFAULT) == "en-US-AndrewMultilingualNeural"
    assert s.voice_for("ja", DEFAULT) == "ja-JP-KeitaNeural"
    assert s.voice_for("zh", DEFAULT) == "zh-CN-YunxiNeural"


def test_override_and_auto(tmp_path):
    db = SettingsDB(tmp_path / "s.db")
    db.set_voice(1, "ja", "ja-JP-KeitaNeural")
    assert db.get_user(1).voice_for("ja", DEFAULT) == "ja-JP-KeitaNeural"
    db.set_voice(1, "ja", None)  # 자동으로
    assert db.get_user(1).voice_for("ja", DEFAULT) == "ja-JP-NanamiNeural"
    with pytest.raises(ValueError):
        db.set_voice(1, "ja", "ko-KR-SunHiNeural")  # 언어가 다른 목소리는 거부


def test_users_are_independent_and_reset(tmp_path):
    db = SettingsDB(tmp_path / "s.db")
    db.set_voice(1, "ko", "ko-KR-InJoonNeural")
    db.set_rate(1, 30)
    db.set_pitch(1, -10)
    assert db.get_user(2).voice_for("ko", DEFAULT) == DEFAULT
    s = db.get_user(1)
    assert (s.rate, s.pitch) == (30, -10)
    db.set_rate(1, 999)  # 범위를 넘으면 잘라낸다
    assert db.get_user(1).rate == 100
    db.reset_user(1)
    assert db.get_user(1).voice_for("ko", DEFAULT) == DEFAULT


def test_settings_persist_across_restart(tmp_path):
    db = SettingsDB(tmp_path / "s.db")
    db.set_voice(1, "en", "en-US-BrianMultilingualNeural")
    db.set_read_channel(10, 20)
    db.set_han_lang(10, "zh")
    db.close()
    db = SettingsDB(tmp_path / "s.db")
    assert db.get_user(1).voice_for("en", DEFAULT) == "en-US-BrianMultilingualNeural"
    assert db.get_read_channel(10) == 20
    assert db.get_han_lang(10) == "zh"
    assert db.get_han_lang(11) == "ja"


def test_migrates_old_read_channels_json(tmp_path):
    (tmp_path / "read_channels.json").write_text(json.dumps({"10": 20}))
    db = SettingsDB(tmp_path / "s.db")
    assert db.get_read_channel(10) == 20
    assert not (tmp_path / "read_channels.json").exists()


def test_voice_catalog():
    assert all(v.lang == lang for lang, vs in voices.VOICES.items() for v in vs)
    # 영어 칸은 다른 알파벳 언어도 읽을 수 있게 다국어 목소리만.
    assert all("Multilingual" in v.id for v in voices.VOICES["en"])
    for gender in ("F", "M"):
        for lang, vid in voices.DEFAULT_BY_GENDER[gender].items():
            assert voices.is_known(vid, lang) and voices.BY_ID[vid].gender == gender
    assert voices.fallback_for("ja-JP-NanamiNeural") == "en-US-AvaMultilingualNeural"
    assert voices.fallback_for("ko-KR-HyunsuMultilingualNeural") is None  # 이미 다국어


def test_parse_guild_ids():
    from ttsbot.config import parse_guild_ids

    assert parse_guild_ids("") == frozenset()
    assert parse_guild_ids("1, 2,3", "") == {1, 2, 3}
    assert parse_guild_ids("1 2", "2") == {1, 2}  # 예전 DEV_GUILD_ID도 합친다
    assert parse_guild_ids("", "5") == {5}
    with pytest.raises(SystemExit):
        parse_guild_ids("12a")
