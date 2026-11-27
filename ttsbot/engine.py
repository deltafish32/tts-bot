"""Edge TTS 합성, 음성 캐시, 합성 작업 관리.

Edge TTS는 Microsoft Edge 읽어주기 기능의 비공식 API다. 빠르고 가볍지만 인터넷이 필요하고,
Microsoft 쪽 변경으로 막히면 edge-tts 패키지를 최신으로 올려야 한다.
"""
from __future__ import annotations

import asyncio
import hashlib
import logging
import os
import time
import uuid
from dataclasses import dataclass
from pathlib import Path

from . import voices

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class SpeechRequest:
    text: str
    lang: str
    voice: str
    rate: int = 0  # %
    pitch: int = 0  # Hz

    @property
    def rate_str(self) -> str:
        return f"{self.rate:+d}%"

    @property
    def pitch_str(self) -> str:
        return f"{self.pitch:+d}Hz"

    def cache_key(self) -> str:
        raw = f"edge|{self.voice}|{self.rate}|{self.pitch}|{self.text}"
        return hashlib.sha256(raw.encode()).hexdigest()[:32]


class EdgeEngine:
    ext = ".mp3"
    concurrency = 3  # 동시에 보낼 요청 수

    def ext_for(self, req: SpeechRequest) -> str:
        return self.ext

    def __init__(self, timeout: float = 10.0):
        import edge_tts

        self._edge_tts = edge_tts
        self.timeout = timeout

    async def _download(self, req: SpeechRequest, voice: str, path: Path) -> None:
        size = 0
        communicate = self._edge_tts.Communicate(req.text, voice, rate=req.rate_str, pitch=req.pitch_str)
        with open(path, "wb") as f:
            async for chunk in communicate.stream():
                if chunk["type"] == "audio":
                    f.write(chunk["data"])
                    size += len(chunk["data"])
        if size == 0:
            raise RuntimeError("Edge TTS가 빈 음성을 돌려줬습니다")

    async def synthesize(self, req: SpeechRequest, path: Path) -> None:
        """지정 목소리로 두 번 시도하고, 그래도 안 되면 다국어 목소리로 한 번 더 시도한다.

        같은 요청이 가끔 'NoAudioReceived'로 실패했다가 다시 하면 되는 경우가 있었다 (실측).
        """
        attempts = [req.voice, req.voice]
        fallback = voices.fallback_for(req.voice)
        if fallback:
            attempts.append(fallback)
        last: Exception | None = None
        for i, voice in enumerate(attempts):
            try:
                await asyncio.wait_for(self._download(req, voice, path), self.timeout)
                if i:
                    log.info("Edge TTS %d번째 시도에 성공 (%s)", i + 1, voice)
                return
            except asyncio.CancelledError:
                path.unlink(missing_ok=True)
                raise
            except Exception as e:
                path.unlink(missing_ok=True)
                last = e
                log.warning("Edge TTS 실패 (%s, %s): %s: %s", voice, req.lang, type(e).__name__, e)
                await asyncio.sleep(0.2)
        assert last is not None
        raise last


class MeloEngine:
    """로컬 MeloTTS 한국어 합성. 인터넷이 필요 없고 속도가 일정하지만, RAM을 약 2.5GB 쓰고
    짧은 문장도 1.3~1.6초 걸린다 (4코어 실측). 전용 스레드 하나에서 순서대로 합성한다."""

    ext = ".wav"

    def __init__(self, threads: int = 4):
        import concurrent.futures

        import soundfile
        import torch
        from melo.api import TTS

        self._soundfile = soundfile
        # 8스레드는 호스트와 코어를 다퉈 오히려 느려졌다 (실측). 기본 4.
        torch.set_num_threads(threads)
        t = time.perf_counter()
        self.model = TTS(language="KR", device="cpu")
        self.speaker_id = next(iter(self.model.hps.data.spk2id.values()))
        self.sample_rate = self.model.hps.data.sampling_rate
        # 첫 합성은 지연 로딩 때문에 20초 가까이 걸리므로 미리 한 번 돌린다.
        self.model.tts_to_file("준비 완료.", self.speaker_id, None, quiet=True)
        log.info("MeloTTS 준비 %.1f초", time.perf_counter() - t)
        self._executor = concurrent.futures.ThreadPoolExecutor(max_workers=1, thread_name_prefix="melo")

    def _synthesize_sync(self, text: str, speed: float, path: Path) -> None:
        audio = self.model.tts_to_file(text, self.speaker_id, None, speed=speed, quiet=True)
        # .part 임시 이름으로 쓰기도 하므로 형식을 확장자로 추론하지 않게 지정한다.
        self._soundfile.write(str(path), audio, self.sample_rate, format="WAV", subtype="PCM_16")

    async def synthesize(self, req: SpeechRequest, path: Path) -> None:
        from .textproc import sanitize_for_melo

        text = sanitize_for_melo(req.text)
        if not text:
            raise ValueError("MeloTTS로 읽을 수 있는 글자가 없습니다")
        speed = max(0.5, 1 + req.rate / 100)  # 높낮이(pitch)는 MeloTTS에서 지원하지 않는다
        fut = asyncio.get_running_loop().run_in_executor(self._executor, self._synthesize_sync, text, speed, path)
        try:
            await asyncio.shield(fut)
        except asyncio.CancelledError:
            # 스레드 작업은 중간에 멈출 수 없으니, 끝나면 파일만 지운다.
            fut.add_done_callback(lambda _: path.unlink(missing_ok=True))
            raise

    def close(self) -> None:
        self._executor.shutdown(wait=False, cancel_futures=True)


class RoutingEngine:
    """목소리에 따라 MeloTTS 또는 Edge TTS로 보낸다. MeloTTS가 꺼져 있거나 실패하면 Edge(선희)로."""

    concurrency = EdgeEngine.concurrency

    def __init__(self, edge: EdgeEngine, melo: MeloEngine | None = None):
        self.edge = edge
        self.melo = melo

    def _uses_melo(self, req: SpeechRequest) -> bool:
        return self.melo is not None and voices.is_melo(req.voice)

    def ext_for(self, req: SpeechRequest) -> str:
        return MeloEngine.ext if self._uses_melo(req) else EdgeEngine.ext

    def _edge_substitute(self, req: SpeechRequest) -> SpeechRequest:
        if not voices.is_melo(req.voice):
            return req
        return SpeechRequest(req.text, req.lang, voices.fallback_for(req.voice) or "ko-KR-SunHiNeural", req.rate, req.pitch)

    async def synthesize(self, req: SpeechRequest, path: Path) -> None:
        if self._uses_melo(req):
            assert self.melo is not None
            try:
                await self.melo.synthesize(req, path)
                return
            except asyncio.CancelledError:
                raise
            except Exception as e:
                path.unlink(missing_ok=True)
                log.warning("MeloTTS 실패, Edge로 대신 읽음: %s: %s", type(e).__name__, e)
            # Edge 결과는 mp3지만 FFmpeg가 내용을 보고 읽으므로 확장자가 달라도 재생된다.
        await self.edge.synthesize(self._edge_substitute(req), path)

    def close(self) -> None:
        if self.melo:
            self.melo.close()


class AudioCache:
    """짧은 문장의 합성 결과를 파일로 남겨 다시 합성하지 않는다. 목소리·속도·높낮이별로 따로 저장된다."""

    def __init__(self, directory: Path, max_chars: int, max_files: int):
        self.dir = directory
        self.dir.mkdir(parents=True, exist_ok=True)
        self.max_chars = max_chars
        self.max_files = max_files

    def cacheable(self, req: SpeechRequest) -> bool:
        return len(req.text) <= self.max_chars

    def path_for(self, req: SpeechRequest, ext: str) -> Path:
        return self.dir / f"{req.cache_key()}{ext}"

    def get(self, req: SpeechRequest, ext: str) -> Path | None:
        if not self.cacheable(req):
            return None
        path = self.path_for(req, ext)
        if path.exists():
            os.utime(path)  # 최근 사용 시각 갱신 (오래 안 쓴 것부터 지운다)
            return path
        return None

    def prune(self) -> None:
        files = [p for p in self.dir.iterdir() if p.suffix in (".wav", ".mp3")]
        excess = len(files) - self.max_files
        if excess <= 0:
            return
        files.sort(key=lambda p: p.stat().st_mtime)
        for p in files[:excess]:
            p.unlink(missing_ok=True)


@dataclass
class Clip:
    path: Path
    temporary: bool  # 재생 후 지워야 하는 파일인지

    def discard(self) -> None:
        if self.temporary:
            self.path.unlink(missing_ok=True)


class Synthesizer:
    """합성 요청을 asyncio Task로 돌린다. 동시 실행 수는 엔진이 정한다."""

    def __init__(self, engine, cache: AudioCache, tmp_dir: Path):
        self.engine = engine
        self.cache = cache
        self.tmp_dir = tmp_dir
        self.tmp_dir.mkdir(parents=True, exist_ok=True)
        for leftover in self.tmp_dir.iterdir():
            leftover.unlink(missing_ok=True)
        self._slots = asyncio.Semaphore(engine.concurrency)

    def submit(self, req: SpeechRequest) -> asyncio.Task[Clip]:
        return asyncio.create_task(self._work(req))

    async def _work(self, req: SpeechRequest) -> Clip:
        ext = self.engine.ext_for(req)
        cached = self.cache.get(req, ext)
        if cached is not None:
            return Clip(cached, temporary=False)
        async with self._slots:
            t = time.perf_counter()
            if self.cache.cacheable(req):
                final = self.cache.path_for(req, ext)
                tmp = final.with_name(f"{final.stem}.{uuid.uuid4().hex}.part")
                await self.engine.synthesize(req, tmp)
                tmp.replace(final)
                self.cache.prune()
                clip = Clip(final, temporary=False)
            else:
                path = self.tmp_dir / f"{uuid.uuid4().hex}{ext}"
                await self.engine.synthesize(req, path)
                clip = Clip(path, temporary=True)
        log.info("합성 %.2f초 (%s, %s, %d자)", time.perf_counter() - t, req.lang, req.voice, len(req.text))
        return clip
