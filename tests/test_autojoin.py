import sqlite3

from ttsbot.bot import route_message
from ttsbot.db import SettingsDB

TTS, READ, OTHER = 10, 20, 30
VC_A, VC_B = 100, 200


def test_tts_channel_ignores_people_not_in_voice():
    assert route_message(TTS, TTS, None, None, None) == "ignore"
    assert route_message(TTS, TTS, None, None, VC_A) == "ignore"


def test_tts_channel_joins_author_voice_channel():
    assert route_message(TTS, TTS, None, VC_A, None) == "join"


def test_tts_channel_reads_same_channel_ignores_other():
    assert route_message(TTS, TTS, None, VC_A, VC_A) == "read"
    assert route_message(TTS, TTS, None, VC_B, VC_A) == "ignore"


def test_read_channel_keeps_old_behaviour():
    # /입장으로 지정한 채널은 봇이 들어가 있을 때만, 글쓴이 위치와 상관없이 읽는다
    assert route_message(READ, TTS, READ, None, VC_A) == "read"
    assert route_message(READ, TTS, READ, VC_A, None) == "ignore"


def test_unrelated_channel_is_ignored():
    assert route_message(OTHER, TTS, READ, VC_A, VC_A) == "ignore"
    assert route_message(OTHER, None, None, VC_A, None) == "ignore"


def test_tts_channel_rules_win_when_same_as_read_channel():
    assert route_message(TTS, TTS, TTS, None, VC_A) == "ignore"
    assert route_message(TTS, TTS, TTS, VC_A, None) == "join"


def test_tts_channel_setting(tmp_path):
    db = SettingsDB(tmp_path / "s.db")
    assert db.get_tts_channel(1) is None
    db.set_read_channel(1, READ)
    db.set_tts_channel(1, TTS)
    assert db.get_tts_channel(1) == TTS
    assert db.get_read_channel(1) == READ  # 서로 덮어쓰지 않는다
    db.set_tts_channel(1, None)
    assert db.get_tts_channel(1) is None
    assert db.get_read_channel(1) == READ


def test_old_database_gets_new_column(tmp_path):
    path = tmp_path / "old.db"
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE guild_settings (guild_id INTEGER PRIMARY KEY, read_channel_id INTEGER, han_lang TEXT)")
    conn.execute("INSERT INTO guild_settings VALUES (1, 20, 'zh')")
    conn.commit()
    conn.close()
    db = SettingsDB(path)
    assert db.get_read_channel(1) == 20
    assert db.get_han_lang(1) == "zh"
    db.set_tts_channel(1, TTS)
    assert db.get_tts_channel(1) == TTS
