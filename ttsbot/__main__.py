"""실행: .venv/bin/python -m ttsbot"""
from __future__ import annotations

import logging
import os
import sys

from .config import Config


def main() -> None:
    cfg = Config.load()
    logging.basicConfig(
        level=os.environ.get("LOG_LEVEL", "INFO"),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    if os.environ.get("VOICE_DEBUG"):  # 음성 연결·DAVE 암호화 문제를 볼 때만 켠다
        for name in ("discord.voice_state", "discord.voice_client", "discord.player", "discord.gateway"):
            logging.getLogger(name).setLevel(logging.DEBUG)

    if not cfg.discord_token:
        sys.exit("DISCORD_TOKEN이 없습니다. .env.example을 .env로 복사하고 토큰을 넣어 주세요.")

    from .bot import TTSBot

    TTSBot(cfg).run(cfg.discord_token, log_handler=None)


if __name__ == "__main__":
    main()
