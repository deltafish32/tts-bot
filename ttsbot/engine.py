"""Edge TTS·Phonon 합성, 음성 캐시, 합성 작업 관리.

Edge TTS는 Microsoft Edge 읽어주기 기능의 비공식 API다. 빠르고 가볍지만 인터넷이 필요하고,
Microsoft 쪽 변경으로 막히면 edge-tts 패키지를 최신으로 올려야 한다.
"""
from __future__ import annotations

import asyncio
import functools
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


def tempo_pitch_filter(rate: int, pitch: int, sample_rate: int, base_f0: float) -> str | None:
    """속도(%)·높낮이(Hz) 설정을 FFmpeg 오디오 필터로 바꾼다. 둘 다 0이면 None.

    높낮이는 재생 속도를 바꿔(asetrate) 음높이를 옮긴 뒤 atempo로 길이를 되돌린다.
    atempo 한 단계는 0.5~2.0배만 받으므로 범위를 넘으면 여러 단계로 나눈다.
    """
    speed = max(0.5, 1 + rate / 100)
    ratio = max(0.5, (base_f0 + pitch) / base_f0)
    if speed == 1 and ratio == 1:
        return None
    parts: list[str] = []
    if ratio != 1:
        parts += [f"asetrate={round(sample_rate * ratio)}", f"aresample={sample_rate}"]
    tempo = speed / ratio
    while tempo < 0.5:
        parts.append("atempo=0.5")
        tempo /= 0.5
    while tempo > 2.0:
        parts.append("atempo=2.0")
        tempo /= 2.0
    if abs(tempo - 1) > 1e-4:
        parts.append(f"atempo={tempo:.4f}")
    return ",".join(parts)


class PhononEngine:
    """로컬 Phonon(gradium/phonon-40m-ko) 한국어 합성. 인터넷 없이 돌고, 4코어 N300에서
    짧은 문장 0.4초 안팎·RAM 약 350MB (실측). 전용 스레드 하나에서 순서대로 합성한다.
    목소리는 모델 기본 목소리와 gradium/phonon-voices 카탈로그의 한국어 목소리 6개.

    이 모델은 duration_delta 조건으로 속도가 거의 바뀌지 않아서 (실측), 속도·높낮이는
    합성 뒤 FFmpeg 필터로 바꾼다.
    """

    ext = ".wav"
    # 기본 목소리의 음높이 중앙값(실측 135~151Hz). 높낮이(Hz) 설정을 비율로 바꿀 때 쓴다.
    BASE_F0 = 140.0

    def __init__(self, model: str, threads: int = 2, voices_dir: Path | None = None):
        import concurrent.futures

        import ptts

        # 단일 스트림은 2스레드가 1·4스레드보다 빨랐다 (실측). 모델을 불러오기 전에 정해야 한다.
        ptts.set_num_threads(threads)
        t = time.perf_counter()
        self.tts = ptts.TTS(model, lang="ko", quant="q8")
        self.sample_rate = self.tts.sample_rate
        # 카탈로그 목소리는 로컬 파일로 등록한다 (인터넷에서 찾지 않게). 파일이 없으면 그 목소리만 Edge로 대신 읽는다.
        self.loaded: set[str] = set()
        for voice_id, embedding in voices.PHONON_EMBEDDINGS.items():
            if embedding is None:
                self.loaded.add(voice_id)
                continue
            path = voices_dir / f"{embedding}.safetensors" if voices_dir else None
            if path is None or not path.is_file():
                log.warning("Phonon 목소리 파일이 없습니다: %s (%s)", voices.label(voice_id), path)
                continue
            self.tts.add_voice(voice_id, str(path))
            self.loaded.add(voice_id)
        self.tts.synth("준비 완료.")  # 첫 합성은 느리므로 미리 한 번 돌린다
        log.info(
            "Phonon 준비 %.1f초 (%s, 스레드 %d, 목소리 %d/%d개)",
            time.perf_counter() - t, model, threads, len(self.loaded), len(voices.PHONON_EMBEDDINGS),
        )
        self._executor = concurrent.futures.ThreadPoolExecutor(max_workers=1, thread_name_prefix="phonon")

    async def _run_ffmpeg(self, src: Path, dst: Path, audio_filter: str) -> None:
        proc = await asyncio.create_subprocess_exec(
            "ffmpeg", "-nostdin", "-loglevel", "error", "-y", "-i", str(src), "-af", audio_filter, "-f", "wav", str(dst),
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.PIPE,
        )
        try:
            _, err = await proc.communicate()
        except asyncio.CancelledError:
            proc.kill()
            raise
        if proc.returncode != 0:
            raise RuntimeError(f"FFmpeg 실패({proc.returncode}): {err.decode(errors='replace').strip()[:200]}")

    async def synthesize(self, req: SpeechRequest, path: Path) -> None:
        if req.voice not in self.loaded:
            raise LookupError(f"불러오지 못한 Phonon 목소리: {req.voice}")
        # 기본 목소리는 이름 없이, 카탈로그 목소리는 등록한 이름(목소리 id)으로 부른다.
        voice = None if voices.PHONON_EMBEDDINGS[req.voice] is None else req.voice
        audio_filter = tempo_pitch_filter(req.rate, req.pitch, self.sample_rate, self.BASE_F0)
        raw = path if audio_filter is None else path.with_name(f"{path.name}.raw")
        # save()는 확장자와 상관없이 16비트 모노 WAV를 쓴다 (.part 임시 이름도 그대로 된다).
        fut = asyncio.get_running_loop().run_in_executor(
            self._executor, functools.partial(self.tts.save, str(raw), req.text, voice=voice)
        )
        try:
            await asyncio.shield(fut)
        except asyncio.CancelledError:
            # 스레드 작업은 중간에 멈출 수 없으니, 끝나면 파일만 지운다.
            fut.add_done_callback(lambda _: raw.unlink(missing_ok=True))
            raise
        if audio_filter is None:
            return
        try:
            await self._run_ffmpeg(raw, path, audio_filter)
        except BaseException:
            path.unlink(missing_ok=True)
            raise
        finally:
            raw.unlink(missing_ok=True)

    def close(self) -> None:
        self._executor.shutdown(wait=False, cancel_futures=True)


class RoutingEngine:
    """목소리에 따라 Phonon(로컬) 또는 Edge TTS로 보낸다. Phonon이 꺼져 있거나 실패하면 Edge로."""

    concurrency = EdgeEngine.concurrency

    def __init__(self, edge: EdgeEngine, phonon: PhononEngine | None = None):
        self.edge = edge
        self.phonon = phonon

    def _uses_phonon(self, req: SpeechRequest) -> bool:
        return self.phonon is not None and voices.is_phonon(req.voice)

    def ext_for(self, req: SpeechRequest) -> str:
        return PhononEngine.ext if self._uses_phonon(req) else EdgeEngine.ext

    def _edge_substitute(self, req: SpeechRequest) -> SpeechRequest:
        if not voices.is_phonon(req.voice):
            return req
        return SpeechRequest(req.text, req.lang, voices.edge_substitute(req.voice), req.rate, req.pitch)

    async def synthesize(self, req: SpeechRequest, path: Path) -> None:
        if self._uses_phonon(req):
            assert self.phonon is not None
            try:
                await self.phonon.synthesize(req, path)
                return
            except asyncio.CancelledError:
                raise
            except Exception as e:
                path.unlink(missing_ok=True)
                log.warning("Phonon 실패, Edge로 대신 읽음: %s: %s", type(e).__name__, e)
            # Edge 결과는 mp3지만 FFmpeg가 내용을 보고 읽으므로 확장자가 달라도 재생된다.
        await self.edge.synthesize(self._edge_substitute(req), path)

    def close(self) -> None:
        if self.phonon:
            self.phonon.close()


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
