import asyncio
from types import SimpleNamespace

from ttsbot.bot import TTSBot


class FakeGuild:
    def __init__(self, gid):
        self.id, self.name, self.member_count, self.left = gid, f"g{gid}", 3, False

    async def leave(self):
        self.left = True


def make_bot(allowed):
    bot = TTSBot.__new__(TTSBot)  # discord 연결 없이 판단 로직만 시험한다
    bot.cfg = SimpleNamespace(allowed_guild_ids=frozenset(allowed))
    return bot


def test_is_allowed():
    bot = make_bot({1, 2})
    assert bot.is_allowed(1) and bot.is_allowed(2)
    assert not bot.is_allowed(3)
    assert bot.is_allowed(None)  # DM
    assert make_bot(set()).is_allowed(3)  # 목록이 비면 모두 허용


def test_leaves_only_unlisted_guilds():
    bot = make_bot({1})
    ok, bad = FakeGuild(1), FakeGuild(9)
    assert asyncio.run(bot._leave_if_not_allowed(ok)) is False and not ok.left
    assert asyncio.run(bot._leave_if_not_allowed(bad)) is True and bad.left
