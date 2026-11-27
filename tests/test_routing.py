"""MeloTTS(로컬)·Edge 라우팅과 실패 시 대체를 실제 합성 없이 확인한다."""
import asyncio
from pathlib import Path

from ttsbot.engine import RoutingEngine, SpeechRequest
from ttsbot.textproc import sanitize_for_melo


class Recorder:
    def __init__(self, fail=False):
        self.calls = []
        self.fail = fail

    async def synthesize(self, req, path: Path):
        self.calls.append(req.voice)
        if self.fail:
            raise RuntimeError("boom")
        path.write_bytes(b"x")

    def close(self):
        pass


MELO = "melo-KR"


def run(engine, req, tmp_path):
    asyncio.run(engine.synthesize(req, tmp_path / "out"))


def test_melo_voice_goes_to_melo(tmp_path):
    edge, melo = Recorder(), Recorder()
    r = RoutingEngine(edge, melo)
    run(r, SpeechRequest("안녕", "ko", MELO), tmp_path)
    assert melo.calls == [MELO] and edge.calls == []
    assert r.ext_for(SpeechRequest("안녕", "ko", MELO)) == ".wav"
    run(r, SpeechRequest("hello", "en", "en-US-AvaMultilingualNeural"), tmp_path)
    assert edge.calls == ["en-US-AvaMultilingualNeural"]


def test_melo_disabled_uses_sunhi(tmp_path):
    edge = Recorder()
    r = RoutingEngine(edge, None)
    run(r, SpeechRequest("안녕", "ko", MELO), tmp_path)
    assert edge.calls == ["ko-KR-SunHiNeural"]
    assert r.ext_for(SpeechRequest("안녕", "ko", MELO)) == ".mp3"


def test_melo_failure_falls_back_to_edge(tmp_path):
    edge, melo = Recorder(), Recorder(fail=True)
    r = RoutingEngine(edge, melo)
    run(r, SpeechRequest("안녕", "ko", MELO), tmp_path)
    assert melo.calls == [MELO] and edge.calls == ["ko-KR-SunHiNeural"]


def test_sanitize_for_melo():
    # MeloTTS는 이 목록 밖의 기호에서 KeyError로 죽었다 (실제로 ';'에서 발생).
    assert sanitize_for_melo("밥 먹었어; 너는?") == "밥 먹었어, 너는?"
    assert sanitize_for_melo("10% 할인 & 무료배송") == "10 퍼센트 할인 앤 무료배송"
    assert sanitize_for_melo('그는 "좋아"라고 했다 (진짜)') == "그는 좋아라고 했다 진짜"
    weird = "".join(chr(c) for c in range(0x21, 0x7F)) + " 한글 「」『』〜×÷°₩ 音楽"
    allowed = set("!?…,.'- ")
    out = sanitize_for_melo(weird)
    assert all("가" <= ch <= "힣" or (ch.isascii() and ch.isalnum()) or ch in allowed for ch in out), out
