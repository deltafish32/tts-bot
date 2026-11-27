"""재생 대기열과 합성 관리를 실제 TTS·디스코드 없이 확인한다."""
import asyncio
from pathlib import Path
from types import SimpleNamespace

from ttsbot.engine import AudioCache, SpeechRequest, Synthesizer
from ttsbot.player import GuildPlayer


class FakeEngine:
    """합성 대신 잠깐 쉬고 파일을 만든다. 실행 중 최대 동시 합성 수를 기록한다."""

    ext = ".mp3"

    def ext_for(self, req):
        return self.ext

    def __init__(self, concurrency=1, delay=0.05):
        self.concurrency = concurrency
        self.delay = delay
        self.done: list[str] = []
        self.running = 0
        self.max_running = 0

    async def synthesize(self, req: SpeechRequest, path: Path) -> None:
        text = req.text
        self.running += 1
        self.max_running = max(self.max_running, self.running)
        try:
            await asyncio.sleep(self.delay)
            path.write_bytes(b"x")
            self.done.append(text)
        finally:
            self.running -= 1


def make(tmp_path, max_queue=10, concurrency=1, cache_max_chars=0):
    engine = FakeEngine(concurrency)
    cache = AudioCache(tmp_path / "cache", max_chars=cache_max_chars, max_files=100)
    synth = Synthesizer(engine, cache, tmp_path / "tmp")
    guild = SimpleNamespace(id=1, name="test", voice_client=None)  # 음성 미접속: 재생은 건너뜀
    return GuildPlayer(guild, synth, max_queue), engine


def R(text, voice="ko-KR-SunHiNeural", rate=0):
    return SpeechRequest(text, "ko", voice, rate)


def reqs(*texts):
    return [R(t) for t in texts]


def leftover_files(tmp_path):
    return sorted(p.name for p in (tmp_path / "tmp").iterdir())


def test_queue_drains_in_order_and_temp_files_removed(tmp_path):
    async def main():
        player, engine = make(tmp_path)
        assert player.enqueue(reqs("가", "나", "다"))
        await asyncio.sleep(0.4)
        assert engine.done == ["가", "나", "다"]
        assert player.queue.empty()
        await player.close()

    asyncio.run(main())
    assert leftover_files(tmp_path) == []


def test_edge_style_concurrency_is_bounded(tmp_path):
    async def main():
        player, engine = make(tmp_path, concurrency=3)
        player.enqueue(reqs(*[str(i) for i in range(8)]))
        await asyncio.sleep(0.5)
        assert sorted(engine.done) == sorted(str(i) for i in range(8))
        assert engine.max_running == 3
        await player.close()

    asyncio.run(main())


def test_queue_limit(tmp_path):
    async def main():
        player, _ = make(tmp_path, max_queue=3)
        assert player.enqueue(reqs("a", "b"))
        assert not player.enqueue(reqs("c", "d"))  # 2 + 2 > 3
        await player.close()

    asyncio.run(main())


def test_clear_cancels_pending_and_cleans_up(tmp_path):
    async def main():
        player, engine = make(tmp_path)
        player.enqueue(reqs(*[str(i) for i in range(8)]))
        await asyncio.sleep(0.01)
        dropped = player.clear()
        assert dropped >= 6
        await asyncio.sleep(0.3)
        assert len(engine.done) <= 2  # 이미 꺼내 기다리던 것만 끝까지 합성
        # 재생 루프는 취소 뒤에도 살아서 새 메시지를 처리해야 한다.
        player.enqueue(reqs("새 메시지"))
        await asyncio.sleep(0.2)
        assert engine.done[-1] == "새 메시지"
        await player.close()

    asyncio.run(main())
    assert leftover_files(tmp_path) == []


def test_cache_hit_skips_synthesis(tmp_path):
    async def main():
        _, engine = make(tmp_path, cache_max_chars=30)
        cache = AudioCache(tmp_path / "cache", max_chars=30, max_files=100)
        synth = Synthesizer(engine, cache, tmp_path / "tmp")
        first = await synth.submit(R("안녕"))
        second = await synth.submit(R("안녕"))
        assert engine.done == ["안녕"]
        assert first.path == second.path and first.path.suffix == ".mp3"
        assert not first.temporary
        # 목소리나 속도가 다르면 캐시를 따로 쓴다.
        third = await synth.submit(R("안녕", voice="ko-KR-InJoonNeural"))
        fourth = await synth.submit(R("안녕", rate=20))
        assert len({first.path, third.path, fourth.path}) == 3
        assert engine.done == ["안녕", "안녕", "안녕"]

    asyncio.run(main())
