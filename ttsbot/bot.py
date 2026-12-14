"""디스코드 TTS 봇: 지정한 텍스트 채널의 메시지를 음성 채널에서 읽는다.

메시지는 문장마다 언어(한국어·영어·일본어·중국어)를 판별해, 보낸 사람이 고른 그 언어 목소리로 읽는다.

TTS 전용 채널(/tts채널)을 정해 두면, 음성 채널에 있는 사람이 거기에 글을 쓸 때 그 음성 채널로
자동으로 들어가 읽는다. 음성 채널에 없는 사람의 글이나, 봇이 다른 음성 채널에 있을 때의 글은 읽지 않는다.

명령어
  /입장 /퇴장 /건너뛰기 /정지
  /tts채널                                                 (서버 관리자)
  /목소리 /외국어목소리 /속도 /높낮이 /내설정 /설정초기화   (사용자별, 모든 서버 공통)
  /한자읽기                                                (서버 관리자)
"""
from __future__ import annotations

import asyncio
import logging
import time

import discord
from discord import app_commands

from . import voices
from .config import Config
from .db import PITCH_RANGE, RATE_RANGE, SettingsDB, UserSettings
from .engine import AudioCache, EdgeEngine, PhononEngine, RoutingEngine, SpeechRequest, Synthesizer
from .player import GuildPlayer
from .textproc import Segment, prepare

log = logging.getLogger(__name__)

SAMPLES = {
    "ko": "안녕하세요. 이 목소리로 읽어 드릴게요.",
    "en": "Hello! I will read your messages with this voice.",
    "ja": "こんにちは。この声で読み上げます。",
    "zh": "你好！我会用这个声音朗读。",
}
FOREIGN_LANG_CHOICES = [
    app_commands.Choice(name="영어·기타 알파벳 (프랑스어 등)", value="en"),
    app_commands.Choice(name="일본어", value="ja"),
    app_commands.Choice(name="중국어", value="zh"),
]
AUTO = "auto"
JOIN_RETRY_AFTER = 60.0  # 자동 입장에 실패하면 이 시간(초) 동안은 다시 시도하지 않는다


def route_message(
    channel_id: int,
    tts_channel: int | None,
    read_channel: int | None,
    author_voice: int | None,
    bot_voice: int | None,
) -> str:
    """메시지를 어떻게 처리할지 정한다: "read"(읽기), "join"(자동 입장 후 읽기), "ignore".

    author_voice / bot_voice: 글쓴이·봇이 들어가 있는 음성 채널 ID (없으면 None)
    """
    if tts_channel is not None and channel_id == tts_channel:
        if author_voice is None:
            return "ignore"  # 음성 채널에 없는 사람
        if bot_voice is None:
            return "join"
        return "read" if bot_voice == author_voice else "ignore"  # 다른 음성 채널은 방해하지 않는다
    if read_channel is not None and channel_id == read_channel:
        return "read" if bot_voice is not None else "ignore"  # /입장으로 지정한 채널: 예전 동작 그대로
    return "ignore"


def missing_permissions(guild: discord.Guild, voice: discord.abc.GuildChannel, text: object = None) -> list[str]:
    """봇에 없는 권한 목록. 권한이 없으면 디스코드는 입장 요청을 응답 없이 무시해 30초 타임아웃이 난다."""
    missing = []
    vperm = voice.permissions_for(guild.me)
    if not vperm.view_channel:
        missing.append(f"{voice.mention}: 채널 보기")
    if not vperm.connect:
        missing.append(f"{voice.mention}: 연결")
    if not vperm.speak:
        missing.append(f"{voice.mention}: 말하기")
    if isinstance(text, discord.abc.GuildChannel) and not text.permissions_for(guild.me).view_channel:
        missing.append(f"{text.mention}: 채널 보기 (메시지를 읽으려면 필요)")
    return missing


def describe_extras(message: discord.Message) -> str:
    """첨부파일·스티커는 내용 대신 종류만 읽는다."""
    parts = []
    images = sum(1 for a in message.attachments if (a.content_type or "").startswith("image/"))
    others = len(message.attachments) - images
    if images:
        parts.append("사진")
    if others:
        parts.append("파일")
    if message.stickers:
        parts.append("스티커")
    return " ".join(parts)


class TTSBot(discord.Client):
    def __init__(self, cfg: Config):
        intents = discord.Intents.default()
        intents.message_content = True  # Developer Portal에서도 켜야 한다
        super().__init__(intents=intents)
        self.cfg = cfg
        self.tree = app_commands.CommandTree(self)
        self.tree.interaction_check = self._interaction_allowed
        self.db = SettingsDB(cfg.data_dir / "settings.db", cfg.han_default_lang)
        self.players: dict[int, GuildPlayer] = {}
        self.synth: Synthesizer | None = None
        self._join_locks: dict[int, asyncio.Lock] = {}
        self._join_failed_at: dict[int, float] = {}
        self._register_commands()

    async def setup_hook(self) -> None:
        edge = EdgeEngine(self.cfg.edge_timeout)
        phonon = None
        if self.cfg.phonon_enabled:
            try:
                phonon = await asyncio.to_thread(
                    PhononEngine, self.cfg.phonon_model, self.cfg.phonon_threads, self.cfg.phonon_voices_dir
                )
            except Exception:
                log.exception("Phonon을 불러오지 못했습니다. 로컬 목소리는 같은 성별의 Edge 목소리로 대신 읽습니다.")
        self.engine = RoutingEngine(edge, phonon)
        cache = AudioCache(self.cfg.cache_dir, self.cfg.cache_max_chars, self.cfg.cache_max_files)
        self.synth = Synthesizer(self.engine, cache, self.cfg.data_dir / "tmp")
        await self._check_edge(edge)
        if self.cfg.allowed_guild_ids:
            log.info("허용 서버 %d개: %s", len(self.cfg.allowed_guild_ids), ", ".join(map(str, sorted(self.cfg.allowed_guild_ids))))
            for guild_id in sorted(self.cfg.allowed_guild_ids):
                await self._sync_guild(guild_id)
        else:
            log.warning("ALLOWED_GUILD_IDS가 비어 있어 모든 서버에서 동작합니다.")
            synced = await self.tree.sync()  # 전역 명령은 반영까지 시간이 걸릴 수 있다
            log.info("명령어 %d개 전역 동기화", len(synced))

    def is_allowed(self, guild_id: int | None) -> bool:
        """화이트리스트 검사. DM(guild_id=None)은 개인 설정 명령만 있으므로 허용한다."""
        return guild_id is None or not self.cfg.allowed_guild_ids or guild_id in self.cfg.allowed_guild_ids

    async def _sync_guild(self, guild_id: int) -> None:
        """서버 하나에 명령어를 등록한다 (서버별 등록은 바로 반영된다). 실패해도 계속한다."""
        guild = discord.Object(id=guild_id)
        self.tree.copy_global_to(guild=guild)
        try:
            synced = await self.tree.sync(guild=guild)
            log.info("서버 %s에 명령어 %d개 등록", guild_id, len(synced))
        except discord.Forbidden:
            # 봇이 아직 그 서버에 없거나 applications.commands 권한 없이 초대된 경우. 초대되면 다시 등록한다.
            log.warning("서버 %s에 명령어를 등록하지 못했습니다 (아직 초대 전이거나 권한 없음).", guild_id)
        except discord.HTTPException as e:
            log.error("서버 %s 명령어 등록 실패: %s", guild_id, e)

    async def _leave_if_not_allowed(self, guild: discord.Guild) -> bool:
        if self.is_allowed(guild.id):
            return False
        log.warning("허용 목록에 없는 서버에서 나감: %s (%s, 멤버 %s명)", guild.name, guild.id, guild.member_count)
        try:
            await guild.leave()
        except discord.HTTPException as e:
            log.error("서버 %s에서 나가지 못했습니다: %s", guild.id, e)
        return True

    async def _check_edge(self, engine: EdgeEngine) -> None:
        """시작할 때 Edge TTS가 응답하는지 한 번 확인한다. 실패해도 봇은 계속 켠다."""
        probe = self.cfg.data_dir / "tmp" / f"probe{engine.ext}"
        t = time.perf_counter()
        try:
            await engine.synthesize(SpeechRequest("준비 완료.", "ko", self.cfg.default_voice), probe)
            log.info("Edge TTS 응답 확인 %.2f초", time.perf_counter() - t)
        except Exception as e:
            log.error("Edge TTS 응답 없음: %s: %s. 인터넷 연결이나 edge-tts 버전을 확인하세요.", type(e).__name__, e)
        finally:
            probe.unlink(missing_ok=True)

    async def on_ready(self) -> None:
        log.info("로그인: %s (서버 %d개)", self.user, len(self.guilds))
        for guild in list(self.guilds):
            await self._leave_if_not_allowed(guild)

    async def on_guild_join(self, guild: discord.Guild) -> None:
        if await self._leave_if_not_allowed(guild):
            return
        log.info("서버에 초대됨: %s (%s)", guild.name, guild.id)
        if self.cfg.allowed_guild_ids:
            await self._sync_guild(guild.id)  # 시작할 때 초대 전이라 등록하지 못했을 수 있다

    async def close(self) -> None:
        for player in list(self.players.values()):
            await player.close()
        self.players.clear()
        if self.synth:
            self.engine.close()
        self.db.close()
        await super().close()

    async def _interaction_allowed(self, interaction: discord.Interaction) -> bool:
        if self.is_allowed(interaction.guild_id):
            return True
        if interaction.type is discord.InteractionType.application_command:  # 자동완성에는 답할 수 없다
            await interaction.response.send_message("이 서버에서는 쓸 수 없는 봇이에요.", ephemeral=True)
        return False

    # ── 대기열 ─────────────────────────────────────────────

    def player_for(self, guild: discord.Guild) -> GuildPlayer:
        assert self.synth is not None
        player = self.players.get(guild.id)
        if player is None:
            player = GuildPlayer(guild, self.synth, self.cfg.max_queue)
            self.players[guild.id] = player
        return player

    async def drop_player(self, guild_id: int) -> None:
        player = self.players.pop(guild_id, None)
        if player:
            await player.close()

    def build_requests(self, segments: list[Segment], settings: UserSettings) -> list[SpeechRequest]:
        return [
            SpeechRequest(s.text, s.lang, settings.voice_for(s.lang, self.cfg.default_voice), settings.rate, settings.pitch)
            for s in segments
        ]

    # ── 이벤트 ─────────────────────────────────────────────

    async def on_message(self, message: discord.Message) -> None:
        guild = message.guild
        if guild is None or message.author.bot or not self.is_allowed(guild.id):
            return
        tts_channel = self.db.get_tts_channel(guild.id)
        read_channel = self.db.get_read_channel(guild.id)
        if message.channel.id not in (tts_channel, read_channel):
            return
        content = message.clean_content
        if self.cfg.ignore_prefix and content.startswith(self.cfg.ignore_prefix):
            return
        vc = guild.voice_client
        connected = isinstance(vc, discord.VoiceClient) and vc.is_connected() and vc.channel is not None
        author = message.author
        author_voice = author.voice.channel if isinstance(author, discord.Member) and author.voice else None
        action = route_message(
            message.channel.id,
            tts_channel,
            read_channel,
            author_voice.id if author_voice else None,
            vc.channel.id if connected else None,
        )
        if action == "ignore":
            return
        if action == "join":
            assert author_voice is not None
            if not await self.auto_join(guild, author_voice):
                return
        segments = prepare(content, self.cfg.max_chars, self.db.get_han_lang(guild.id))
        extras = describe_extras(message)
        if extras:
            segments.append(Segment(extras, "ko"))
        if not segments:
            return
        requests = self.build_requests(segments, self.db.get_user(message.author.id))
        if not self.player_for(guild).enqueue(requests):
            log.warning("[%s] 대기열이 가득 차서 메시지를 건너뜀", guild.name)

    async def clear_stale_voice(self, guild: discord.Guild) -> None:
        """재연결에 실패한 음성 연결이 남아 있으면 강제로 정리한다.

        음성 연결이 끊긴 뒤 다시 붙지 못하면 guild.voice_client가 연결되지 않은 채로 남는다.
        그대로 두면 connect()가 'Already connected'로 계속 실패하고,
        disconnect(force=False)도 연결이 없다며 아무것도 하지 않는다.
        """
        vc = guild.voice_client
        if vc is None or (isinstance(vc, discord.VoiceClient) and vc.is_connected()):
            return
        log.warning("[%s] 끊긴 음성 연결이 남아 있어 정리함", guild.name)
        try:
            await vc.disconnect(force=True)
        except Exception:
            log.exception("[%s] 끊긴 음성 연결 정리 실패", guild.name)
        await self.drop_player(guild.id)

    async def auto_join(self, guild: discord.Guild, target: discord.VoiceChannel | discord.StageChannel) -> bool:
        """TTS 전용 채널에 글이 오면 글쓴이의 음성 채널로 들어간다. 연달아 와도 한 번만 들어간다."""
        lock = self._join_locks.setdefault(guild.id, asyncio.Lock())
        async with lock:
            vc = guild.voice_client
            if isinstance(vc, discord.VoiceClient) and vc.is_connected():
                return vc.channel == target  # 기다리는 사이 먼저 들어갔으면 같은 채널일 때만 읽는다
            failed = self._join_failed_at.get(guild.id)
            if failed is not None and time.monotonic() - failed < JOIN_RETRY_AFTER:
                return False
            missing = missing_permissions(guild, target)
            if missing:
                log.warning("[%s] 자동 입장 권한 부족: %s", guild.name, ", ".join(missing))
                self._join_failed_at[guild.id] = time.monotonic()
                return False
            t = time.perf_counter()
            try:
                await self.clear_stale_voice(guild)
                await target.connect(self_deaf=True)
            except Exception:
                log.exception("[%s] %s 자동 입장 실패", guild.name, target.name)
                self._join_failed_at[guild.id] = time.monotonic()
                return False
            self._join_failed_at.pop(guild.id, None)
            self.player_for(guild)
            log.info("[%s] %s 자동 입장 %.2f초", guild.name, target.name, time.perf_counter() - t)
            return True

    async def on_voice_state_update(
        self, member: discord.Member, before: discord.VoiceState, after: discord.VoiceState
    ) -> None:
        guild = member.guild
        if not self.is_allowed(guild.id):
            return
        if self.user and member.id == self.user.id:
            if after.channel is None:  # 강제로 내보내졌거나 /퇴장
                await self.drop_player(guild.id)
            return
        vc = guild.voice_client
        if not isinstance(vc, discord.VoiceClient) or vc.channel is None:
            return
        # 사람이 모두 나가면 따라 나간다.
        if before.channel == vc.channel and not any(not m.bot for m in vc.channel.members):
            log.info("[%s] 음성 채널이 비어서 퇴장", guild.name)
            await vc.disconnect()
            await self.drop_player(guild.id)

    # ── 설정 안내 ──────────────────────────────────────────

    def describe_settings(self, user_id: int, guild_id: int | None) -> str:
        s = self.db.get_user(user_id)
        lines = []
        for lang in voices.LANGS:
            vid = s.voice_for(lang, self.cfg.default_voice)
            auto = lang != "ko" and not s.overrides.get(lang)
            default = lang == "ko" and not s.ko_voice
            note = " · 자동(한국어 목소리 성별을 따름)" if auto else (" · 기본값" if default else "")
            lines.append(f"- {voices.LANG_NAMES[lang]}: **{voices.label(vid)}**{note}")
        lines.append(f"- 속도 {s.rate:+d}% · 높낮이 {s.pitch:+d}Hz")
        if guild_id is not None:
            tts = self.db.get_tts_channel(guild_id)
            lines.append(f"- 이 서버의 TTS 전용 채널: {f'<#{tts}>' if tts else '없음 (/tts채널로 지정)'}")
            han = "일본어" if self.db.get_han_lang(guild_id) == "ja" else "중국어"
            lines.append(f"- 이 서버에서 한자만 있는 짧은 글(草, 了解 등): {han}로 읽기")
        return "\n".join(lines)

    def try_preview(self, interaction: discord.Interaction, lang: str) -> str:
        """명령을 쓴 사람이 봇과 같은 음성 채널에 있으면 새 설정으로 샘플을 읽어 준다."""
        guild = interaction.guild
        member = interaction.user
        if guild is None or not isinstance(member, discord.Member):
            return ""
        vc = guild.voice_client
        if not isinstance(vc, discord.VoiceClient) or not vc.is_connected():
            return ""
        if member.voice is None or member.voice.channel != vc.channel:
            return ""
        reqs = self.build_requests([Segment(SAMPLES[lang], lang)], self.db.get_user(member.id))
        self.player_for(guild).enqueue(reqs)
        return "\n음성 채널에서 들려 드릴게요."

    # ── 명령어 ─────────────────────────────────────────────

    def _register_commands(self) -> None:
        tree = self.tree

        @tree.command(name="입장", description="내 음성 채널에 들어와 이 채널의 메시지를 읽습니다")
        @app_commands.guild_only()
        async def join(interaction: discord.Interaction) -> None:
            guild = interaction.guild
            member = interaction.user
            assert guild is not None
            if not isinstance(member, discord.Member) or member.voice is None or member.voice.channel is None:
                await interaction.response.send_message("먼저 음성 채널에 들어가 주세요.", ephemeral=True)
                return
            target = member.voice.channel
            missing = missing_permissions(guild, target, interaction.channel)
            if missing:
                await interaction.response.send_message(
                    "봇 권한이 부족해요. 서버 설정 → 역할에서 봇 역할에 아래 권한을 주세요.\n- " + "\n- ".join(missing),
                    ephemeral=True,
                )
                return
            await interaction.response.defer(ephemeral=True, thinking=True)
            vc = guild.voice_client
            try:
                if isinstance(vc, discord.VoiceClient) and vc.is_connected():
                    if vc.channel != target:
                        await vc.move_to(target)
                else:
                    await self.clear_stale_voice(guild)
                    await target.connect(self_deaf=True)
            except Exception as e:
                log.exception("[%s] 음성 채널 입장 실패", guild.name)
                reason = "시간 초과" if isinstance(e, asyncio.TimeoutError) else (str(e) or type(e).__name__)
                await interaction.followup.send(f"음성 채널에 들어가지 못했어요: {reason}", ephemeral=True)
                return
            self._join_failed_at.pop(guild.id, None)
            tts_channel = self.db.get_tts_channel(guild.id)
            if interaction.channel_id != tts_channel:
                self.db.set_read_channel(guild.id, interaction.channel_id)
            self.player_for(guild)
            note = f"\nTTS 전용 채널 <#{tts_channel}>의 메시지도 읽어요." if tts_channel and tts_channel != interaction.channel_id else ""
            await interaction.followup.send(
                f"{target.mention}에 들어왔어요. 이 채널({interaction.channel.mention})의 메시지를 읽습니다.{note}\n"
                f"`{self.cfg.ignore_prefix}`로 시작하는 메시지는 읽지 않아요. 목소리는 `/목소리`로 바꿀 수 있어요.",
                ephemeral=True,
            )

        @tree.command(name="퇴장", description="음성 채널에서 나갑니다")
        @app_commands.guild_only()
        async def leave(interaction: discord.Interaction) -> None:
            guild = interaction.guild
            assert guild is not None
            vc = guild.voice_client
            if vc is None:
                await interaction.response.send_message("음성 채널에 있지 않아요.", ephemeral=True)
                return
            await vc.disconnect(force=True)  # 끊긴 채 남은 연결도 정리되도록
            await self.drop_player(guild.id)
            await interaction.response.send_message("나갔어요.", ephemeral=True)

        @tree.command(name="건너뛰기", description="지금 읽는 문장을 건너뜁니다")
        @app_commands.guild_only()
        async def skip(interaction: discord.Interaction) -> None:
            assert interaction.guild is not None
            player = self.players.get(interaction.guild.id)
            if player:
                player.skip()
            await interaction.response.send_message("건너뛰었어요.", ephemeral=True)

        @tree.command(name="정지", description="대기 중인 메시지를 모두 버립니다")
        @app_commands.guild_only()
        async def stop(interaction: discord.Interaction) -> None:
            assert interaction.guild is not None
            player = self.players.get(interaction.guild.id)
            dropped = player.clear() if player else 0
            await interaction.response.send_message(f"대기 중이던 {dropped}개를 버렸어요.", ephemeral=True)

        # ── 사용자 설정 ──

        @tree.command(name="목소리", description="내 메시지를 읽을 한국어 목소리를 고릅니다 (다른 언어는 성별에 맞춰 자동)")
        @app_commands.rename(voice="목소리")
        @app_commands.describe(voice="한국어 목소리")
        @app_commands.choices(
            voice=[app_commands.Choice(name=v.label, value=v.id) for v in voices.korean_choices(self.cfg.phonon_enabled)]
        )
        async def set_voice(interaction: discord.Interaction, voice: app_commands.Choice[str]) -> None:
            self.db.set_voice(interaction.user.id, "ko", voice.value)
            preview = self.try_preview(interaction, "ko")
            await interaction.response.send_message(
                f"한국어 목소리를 **{voice.name}**(으)로 바꿨어요.\n"
                + self.describe_settings(interaction.user.id, interaction.guild_id)
                + preview,
                ephemeral=True,
            )

        @tree.command(name="외국어목소리", description="영어·일본어·중국어 문장을 읽을 목소리를 따로 고릅니다")
        @app_commands.rename(lang="언어", voice="목소리")
        @app_commands.describe(lang="어느 언어의 목소리를 바꿀지", voice="목록에서 고르세요. '자동'은 한국어 목소리 성별을 따릅니다")
        @app_commands.choices(lang=FOREIGN_LANG_CHOICES)
        async def set_foreign_voice(
            interaction: discord.Interaction, lang: app_commands.Choice[str], voice: str
        ) -> None:
            if voice == AUTO:
                self.db.set_voice(interaction.user.id, lang.value, None)
                msg = f"{lang.name} 목소리를 자동으로 돌렸어요."
            elif voices.is_known(voice, lang.value):
                self.db.set_voice(interaction.user.id, lang.value, voice)
                msg = f"{lang.name} 목소리를 **{voices.label(voice)}**(으)로 바꿨어요."
            else:
                await interaction.response.send_message(
                    f"{lang.name} 목소리 목록에서 골라 주세요. 언어를 먼저 고르면 목록이 바뀌어요.", ephemeral=True
                )
                return
            preview = self.try_preview(interaction, lang.value)
            await interaction.response.send_message(
                msg + "\n" + self.describe_settings(interaction.user.id, interaction.guild_id) + preview,
                ephemeral=True,
            )

        @set_foreign_voice.autocomplete("voice")
        async def foreign_voice_autocomplete(
            interaction: discord.Interaction, current: str
        ) -> list[app_commands.Choice[str]]:
            lang = getattr(interaction.namespace, "언어", None)
            langs = [lang] if lang in ("en", "ja", "zh") else ["en", "ja", "zh"]
            options = [app_commands.Choice(name="자동 (한국어 목소리 성별을 따름)", value=AUTO)]
            for lg in langs:
                prefix = "" if len(langs) == 1 else f"[{voices.LANG_NAMES[lg]}] "
                options += [app_commands.Choice(name=prefix + v.label, value=v.id) for v in voices.VOICES[lg]]
            return [o for o in options if current.lower() in o.name.lower()][:25]

        @tree.command(name="속도", description="내 메시지를 읽는 속도를 바꿉니다 (0이 기본)")
        @app_commands.rename(value="값")
        @app_commands.describe(value=f"퍼센트. {RATE_RANGE[0]}(느리게) ~ +{RATE_RANGE[1]}(빠르게)")
        async def set_rate(
            interaction: discord.Interaction, value: app_commands.Range[int, RATE_RANGE[0], RATE_RANGE[1]]
        ) -> None:
            self.db.set_rate(interaction.user.id, value)
            preview = self.try_preview(interaction, "ko")
            await interaction.response.send_message(f"읽는 속도를 {value:+d}%로 바꿨어요.{preview}", ephemeral=True)

        @tree.command(name="높낮이", description="내 목소리 높낮이를 바꿉니다 (0이 기본)")
        @app_commands.rename(value="값")
        @app_commands.describe(value=f"Hz. {PITCH_RANGE[0]}(낮게) ~ +{PITCH_RANGE[1]}(높게)")
        async def set_pitch(
            interaction: discord.Interaction, value: app_commands.Range[int, PITCH_RANGE[0], PITCH_RANGE[1]]
        ) -> None:
            self.db.set_pitch(interaction.user.id, value)
            preview = self.try_preview(interaction, "ko")
            await interaction.response.send_message(f"높낮이를 {value:+d}Hz로 바꿨어요.{preview}", ephemeral=True)

        @tree.command(name="내설정", description="내 목소리 설정을 봅니다")
        async def show_settings(interaction: discord.Interaction) -> None:
            await interaction.response.send_message(
                "내 목소리 설정 (모든 서버 공통)\n" + self.describe_settings(interaction.user.id, interaction.guild_id),
                ephemeral=True,
            )

        @tree.command(name="설정초기화", description="내 목소리·속도·높낮이 설정을 기본값으로 돌립니다")
        async def reset_settings(interaction: discord.Interaction) -> None:
            self.db.reset_user(interaction.user.id)
            await interaction.response.send_message(
                "기본값으로 돌렸어요.\n" + self.describe_settings(interaction.user.id, interaction.guild_id),
                ephemeral=True,
            )

        # ── 서버 설정 ──

        @tree.command(name="tts채널", description="이 채널을 TTS 전용 채널로 정합니다 (음성 채널에 있는 사람의 글이면 자동 입장)")
        @app_commands.guild_only()
        @app_commands.default_permissions(manage_guild=True)
        @app_commands.rename(mode="설정")
        @app_commands.choices(
            mode=[
                app_commands.Choice(name="이 채널을 TTS 전용으로 지정", value="set"),
                app_commands.Choice(name="TTS 전용 채널 해제", value="unset"),
            ]
        )
        async def set_tts_channel(interaction: discord.Interaction, mode: app_commands.Choice[str]) -> None:
            guild = interaction.guild
            assert guild is not None
            if mode.value == "unset":
                old = self.db.get_tts_channel(guild.id)
                self.db.set_tts_channel(guild.id, None)
                msg = f"TTS 전용 채널(<#{old}>)을 해제했어요." if old else "지정된 TTS 전용 채널이 없어요."
                await interaction.response.send_message(msg, ephemeral=True)
                return
            channel = interaction.channel
            if isinstance(channel, discord.abc.GuildChannel) and not channel.permissions_for(guild.me).view_channel:
                await interaction.response.send_message(
                    "봇이 이 채널을 볼 수 없어요. 봇 역할에 이 채널의 '채널 보기' 권한을 주세요.", ephemeral=True
                )
                return
            self.db.set_tts_channel(guild.id, interaction.channel_id)
            self._join_failed_at.pop(guild.id, None)
            await interaction.response.send_message(
                f"이 채널({channel.mention})을 TTS 전용 채널로 정했어요.\n"
                "- 음성 채널에 있는 사람이 여기에 글을 쓰면, 봇이 그 음성 채널로 들어와 읽어요.\n"
                "- 음성 채널에 없는 사람의 글은 읽지 않아요.\n"
                "- 봇이 이미 다른 음성 채널에 있으면 그 채널 사람들의 글만 읽어요.\n"
                "- 음성 채널에 사람이 없으면 봇은 나가요.",
                ephemeral=False,
            )

        @tree.command(name="한자읽기", description="한자만 있는 짧은 글(草, 了解 등)을 어느 언어로 읽을지 정합니다")
        @app_commands.guild_only()
        @app_commands.default_permissions(manage_guild=True)
        @app_commands.rename(lang="언어")
        @app_commands.choices(
            lang=[app_commands.Choice(name="일본어", value="ja"), app_commands.Choice(name="중국어", value="zh")]
        )
        async def set_han_lang(interaction: discord.Interaction, lang: app_commands.Choice[str]) -> None:
            assert interaction.guild_id is not None
            self.db.set_han_lang(interaction.guild_id, lang.value)
            await interaction.response.send_message(
                f"이 서버에서 한자만 있는 짧은 글은 {lang.name}로 읽어요. "
                "(한자가 4자 이상이거나 중국어 전용 글자가 있으면 항상 중국어로 읽어요.)",
                ephemeral=True,
            )
