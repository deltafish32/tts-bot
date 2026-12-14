"""Phonon(로컬)·Edge 라우팅, 실패 시 대체, 속도·높낮이 필터를 실제 합성 없이 확인한다."""
import asyncio
from pathlib import Path

from ttsbot.engine import PhononEngine, RoutingEngine, SpeechRequest, tempo_pitch_filter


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


PHONON = "phonon-ko"


def run(engine, req, tmp_path):
    asyncio.run(engine.synthesize(req, tmp_path / "out"))


def test_phonon_voice_goes_to_phonon(tmp_path):
    edge, phonon = Recorder(), Recorder()
    r = RoutingEngine(edge, phonon)
    run(r, SpeechRequest("안녕", "ko", PHONON), tmp_path)
    assert phonon.calls == [PHONON] and edge.calls == []
    assert r.ext_for(SpeechRequest("안녕", "ko", PHONON)) == ".wav"
    run(r, SpeechRequest("hello", "en", "en-US-AvaMultilingualNeural"), tmp_path)
    assert edge.calls == ["en-US-AvaMultilingualNeural"]


def test_phonon_disabled_uses_same_gender_edge_voice(tmp_path):
    edge = Recorder()
    r = RoutingEngine(edge, None)
    run(r, SpeechRequest("안녕", "ko", PHONON), tmp_path)
    assert edge.calls == ["ko-KR-InJoonNeural"]
    assert r.ext_for(SpeechRequest("안녕", "ko", PHONON)) == ".mp3"


def test_phonon_failure_falls_back_to_edge(tmp_path):
    edge, phonon = Recorder(), Recorder(fail=True)
    r = RoutingEngine(edge, phonon)
    run(r, SpeechRequest("안녕", "ko", PHONON), tmp_path)
    assert phonon.calls == [PHONON] and edge.calls == ["ko-KR-InJoonNeural"]


def _tempos(f: str) -> float:
    out = 1.0
    for part in f.split(","):
        if part.startswith("atempo="):
            t = float(part.split("=")[1])
            assert 0.5 <= t <= 2.0, f  # atempo 한 단계가 받는 범위
            out *= t
    return out


def test_tempo_pitch_filter():
    sr, f0 = 24000, PhononEngine.BASE_F0
    assert tempo_pitch_filter(0, 0, sr, f0) is None
    assert tempo_pitch_filter(100, 0, sr, f0) == "atempo=2.0000"
    assert tempo_pitch_filter(-50, 0, sr, f0) == "atempo=0.5000"
    # 높낮이만 바꾸면 asetrate로 올린 만큼 atempo로 길이를 되돌린다.
    f = tempo_pitch_filter(0, 50, sr, f0)
    ratio = (f0 + 50) / f0
    assert f.startswith(f"asetrate={round(sr * ratio)},aresample={sr},")
    assert abs(_tempos(f) * ratio - 1) < 1e-3
    # 범위 양 끝 조합에서도 atempo 각 단계가 0.5~2.0 안이고 전체 속도가 맞는다.
    for rate in (-50, 0, 100):
        for pitch in (-50, 50):
            f = tempo_pitch_filter(rate, pitch, sr, f0)
            ratio = (f0 + pitch) / f0
            assert abs(_tempos(f) * ratio - (1 + rate / 100)) < 1e-3, f


def test_phonon_voices_registry():
    from ttsbot import voices

    ids = [v.id for v in voices.PHONON_VOICES]
    assert len(ids) == len(set(ids)) == 7
    assert all(voices.is_phonon(i) and voices.is_known(i, "ko") for i in ids)
    # 디스코드 선택지는 25개까지
    assert len(voices.korean_choices(True)) <= 25
    assert voices.korean_choices(False) == voices.VOICES["ko"]
    # 카탈로그 목소리 파일 이름은 서로 달라야 한다
    files = [e for e in voices.PHONON_EMBEDDINGS.values() if e]
    assert len(files) == len(set(files)) == 6


def test_phonon_female_voice_falls_back_to_female_edge(tmp_path):
    from ttsbot import voices

    edge = Recorder()
    r = RoutingEngine(edge, None)
    run(r, SpeechRequest("안녕", "ko", "phonon-yerin"), tmp_path)
    assert edge.calls == ["ko-KR-SunHiNeural"]
    # 외국어는 한국어 목소리 성별을 따른다
    assert voices.resolve("en", "phonon-mijin", {}) == "en-US-AvaMultilingualNeural"
    assert voices.resolve("en", "phonon-jinwoo", {}) == "en-US-AndrewMultilingualNeural"
