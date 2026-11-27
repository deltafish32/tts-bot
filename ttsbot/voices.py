"""언어별 Edge TTS 목소리 목록과 사용자 설정 → 실제 목소리 결정 규칙.

영어 칸은 다국어(Multilingual) 목소리만 둔다. 알파벳만 있는 문장은 프랑스어·스페인어일 수도
있는데, 다국어 목소리는 언어를 스스로 알아내 각 언어 발음으로 읽기 때문이다 (실측 확인).
"""
from __future__ import annotations

from dataclasses import dataclass

LANGS = ("ko", "en", "ja", "zh")
LANG_NAMES = {"ko": "한국어", "en": "영어·기타 알파벳", "ja": "일본어", "zh": "중국어"}


@dataclass(frozen=True)
class Voice:
    id: str  # Edge TTS ShortName
    label: str  # 디스코드에 보일 이름
    gender: str  # "F" | "M"
    lang: str


def _v(id: str, label: str, gender: str, lang: str) -> Voice:
    return Voice(id, label, gender, lang)


VOICES: dict[str, list[Voice]] = {
    "ko": [
        _v("ko-KR-SunHiNeural", "선희 (여)", "F", "ko"),
        _v("ko-KR-InJoonNeural", "인준 (남)", "M", "ko"),
        _v("ko-KR-HyunsuMultilingualNeural", "현수 (남, 다국어)", "M", "ko"),
    ],
    "en": [
        _v("en-US-AvaMultilingualNeural", "Ava (여, 미국)", "F", "en"),
        _v("en-US-EmmaMultilingualNeural", "Emma (여, 미국)", "F", "en"),
        _v("en-US-AndrewMultilingualNeural", "Andrew (남, 미국)", "M", "en"),
        _v("en-US-BrianMultilingualNeural", "Brian (남, 미국)", "M", "en"),
        _v("en-AU-WilliamMultilingualNeural", "William (남, 호주)", "M", "en"),
    ],
    "ja": [
        _v("ja-JP-NanamiNeural", "나나미 (여)", "F", "ja"),
        _v("ja-JP-KeitaNeural", "케이타 (남)", "M", "ja"),
    ],
    "zh": [
        _v("zh-CN-XiaoxiaoNeural", "샤오샤오 (여, 표준어)", "F", "zh"),
        _v("zh-CN-XiaoyiNeural", "샤오이 (여, 표준어)", "F", "zh"),
        _v("zh-CN-YunxiNeural", "윈시 (남, 표준어)", "M", "zh"),
        _v("zh-CN-YunjianNeural", "윈젠 (남, 표준어)", "M", "zh"),
        _v("zh-TW-HsiaoChenNeural", "샤오천 (여, 대만)", "F", "zh"),
        _v("zh-TW-YunJheNeural", "윈저 (남, 대만)", "M", "zh"),
    ],
}
# 로컬 MeloTTS 한국어 화자(1명). MELO_ENABLED=true일 때만 고를 수 있다.
# 피치 실측 184~204Hz로 SunHi(229Hz)와 같은 여성 음역.
MELO_VOICE = _v("melo-KR", "멜로 (여, 로컬 합성 · 속도 일정)", "F", "ko")
BY_ID: dict[str, Voice] = {v.id: v for vs in VOICES.values() for v in vs}
BY_ID[MELO_VOICE.id] = MELO_VOICE


def is_melo(voice_id: str) -> bool:
    return voice_id == MELO_VOICE.id


def korean_choices(melo_enabled: bool) -> list[Voice]:
    return VOICES["ko"] + ([MELO_VOICE] if melo_enabled else [])

# 한국어 목소리의 성별에 맞춰 다른 언어 목소리를 자동으로 고른다.
DEFAULT_BY_GENDER = {
    "F": {"ko": "ko-KR-SunHiNeural", "en": "en-US-AvaMultilingualNeural", "ja": "ja-JP-NanamiNeural", "zh": "zh-CN-XiaoxiaoNeural"},
    "M": {"ko": "ko-KR-InJoonNeural", "en": "en-US-AndrewMultilingualNeural", "ja": "ja-JP-KeitaNeural", "zh": "zh-CN-YunxiNeural"},
}
# 지정한 목소리가 음성을 못 만들면 다국어 목소리로 한 번 더 시도한다.
FALLBACK_BY_GENDER = {"F": "en-US-AvaMultilingualNeural", "M": "ko-KR-HyunsuMultilingualNeural"}


def is_known(voice_id: str, lang: str | None = None) -> bool:
    v = BY_ID.get(voice_id)
    return v is not None and (lang is None or v.lang == lang)


def label(voice_id: str) -> str:
    v = BY_ID.get(voice_id)
    return v.label if v else voice_id


def resolve(lang: str, ko_voice: str, overrides: dict[str, str | None]) -> str:
    """사용자 설정으로 이 언어에 쓸 목소리를 정한다.

    ko_voice: 사용자가 고른 한국어 목소리 (없으면 서버 기본값이 들어온다)
    overrides: 언어별로 직접 고른 목소리. None이면 한국어 목소리 성별을 따라간다.
    """
    if lang == "ko":
        return ko_voice
    chosen = overrides.get(lang)
    if chosen and is_known(chosen, lang):
        return chosen
    gender = BY_ID[ko_voice].gender if ko_voice in BY_ID else "F"
    return DEFAULT_BY_GENDER[gender][lang]


def fallback_for(voice_id: str) -> str | None:
    if is_melo(voice_id):
        return "ko-KR-SunHiNeural"  # MeloTTS가 꺼져 있거나 실패하면 같은 여성 한국어 목소리로
    gender = BY_ID[voice_id].gender if voice_id in BY_ID else "F"
    fb = FALLBACK_BY_GENDER[gender]
    return None if fb == voice_id else fb
