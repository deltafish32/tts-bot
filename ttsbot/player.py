"""서버별 재생 대기열.

메시지가 들어오면 문장마다 합성을 바로 예약하고, 재생 루프는 순서대로 기다렸다가 튼다.
그래서 앞 문장을 재생하는 동안 다음 문장 합성이 진행된다.
"""
from __future__ import annotations

import asyncio
import logging

import discord

from .engine import Clip, SpeechRequest, Synthesizer

log = logging.getLogger(__name__)


def _discard_when_done(fut: asyncio.Future[Clip]) -> None:
    if not fut.cancelled() and fut.exception() is None:
        fut.result().discard()


class GuildPlayer:
    def __init__(self, guild: discord.Guild, synth: Synthesizer, max_queue: int):
        self.guild = guild
        self.synth = synth
        self.max_queue = max_queue
        self.queue: asyncio.Queue[asyncio.Task[Clip]] = asyncio.Queue()
        self._generation = 0  # /정지 때마다 올려서 이미 꺼낸 항목도 버리게 한다
        self._task = asyncio.create_task(self._run(), name=f"player-{guild.id}")

    def enqueue(self, requests: list[SpeechRequest]) -> bool:
        if self.queue.qsize() + len(requests) > self.max_queue:
            return False
        for req in requests:
            self.queue.put_nowait(self.synth.submit(req))
        return True

    def skip(self) -> None:
        vc = self.guild.voice_client
        if isinstance(vc, discord.VoiceClient) and vc.is_playing():
            vc.stop()

    def clear(self) -> int:
        """대기 중인 문장을 모두 버리고 지금 재생 중인 것도 멈춘다."""
        self._generation += 1
        dropped = 0
        while not self.queue.empty():
            fut = self.queue.get_nowait()
            if not fut.cancel():  # 이미 끝난 합성이면 파일만 지운다
                _discard_when_done(fut)
            dropped += 1
        self.skip()
        return dropped

    async def close(self) -> None:
        self.clear()
        self._task.cancel()
        try:
            await self._task
        except asyncio.CancelledError:
            pass

    async def _run(self) -> None:
        while True:
            fut = await self.queue.get()
            if fut.cancelled():
                continue
            generation = self._generation
            try:
                clip = await fut
            except asyncio.CancelledError:
                if fut.cancelled() and not asyncio.current_task().cancelling():
                    continue  # 합성 작업만 취소된 경우. 재생 루프는 계속 돈다
                raise
            except Exception as e:
                log.error("[%s] 합성 실패: %s: %s", self.guild.name, type(e).__name__, e)
                continue
            if generation != self._generation:
                clip.discard()
                continue
            try:
                await self._play(clip)
            except Exception:
                log.exception("[%s] 재생 실패", self.guild.name)
            finally:
                clip.discard()

    async def _play(self, clip: Clip) -> None:
        vc = self.guild.voice_client
        if not isinstance(vc, discord.VoiceClient) or not vc.is_connected():
            return
        loop = asyncio.get_running_loop()
        finished = asyncio.Event()

        def after(error: Exception | None) -> None:
            if error:
                log.error("[%s] 재생 오류: %s", self.guild.name, error)
            loop.call_soon_threadsafe(finished.set)

        conn = getattr(vc, "_connection", None)  # discord.py 내부 상태: DAVE(E2EE) 진단용
        # DAVE 채널에서 암호화 세션이 준비되기 전에 보내면 discord.py가 평문으로 보내서
        # 듣는 쪽에서 재생되지 않는다. 입장 직후나 사람이 들고 날 때 잠깐 기다린다.
        if getattr(conn, "dave_protocol_version", 0):
            for _ in range(50):  # 최대 5초
                if getattr(conn, "can_encrypt", True):
                    break
                await asyncio.sleep(0.1)
            else:
                log.warning("[%s] DAVE 암호화가 5초 안에 준비되지 않았습니다", self.guild.name)
        log.info(
            "[%s] 재생 시작: %s (DAVE v%s, 암호화 준비 %s)",
            self.guild.name,
            clip.path.name,
            getattr(conn, "dave_protocol_version", "?"),
            getattr(conn, "can_encrypt", "?"),
        )
        started = loop.time()
        vc.play(discord.FFmpegPCMAudio(str(clip.path)), after=after)
        await finished.wait()
        log.info("[%s] 재생 끝: %.2f초", self.guild.name, loop.time() - started)
