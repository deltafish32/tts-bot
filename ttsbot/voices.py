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
# 로컬 Phonon 한국어 목소리. PHONON_ENABLED=true일 때만 고를 수 있다.
# 값은 gradium/phonon-voices 카탈로그의 voice_id(목소리 파일 이름). None은 모델에 든 기본 목소리.
# 성별은 카탈로그 표기를 따랐다. 음높이 실측 중앙값: 기본 140~160Hz, 예린·미진·혜선 약 245Hz,
# 현우 178Hz, 진우 155Hz, 경민 202Hz.
PHONON: list[tuple[Voice, str | None]] = [
    (_v("phonon-ko", "포논 (남, 로컬)", "M", "ko"), None),
    (_v("phonon-yerin", "예린 (여, 로컬)", "F", "ko"), "m53CDWnTOObw46D8"),
    (_v("phonon-mijin", "미진 (여, 로컬)", "F", "ko"), "H0WjBRkRqKpzxPh5"),
    (_v("phonon-hyesun", "혜선 (여, 로컬)", "F", "ko"), "HCTEsoihszkrGi2w"),
    (_v("phonon-hyunwoo", "현우 (남, 로컬)", "M", "ko"), "6IV9sp4Tw1mEQxLL"),
    (_v("phonon-jinwoo", "진우 (남, 로컬)", "M", "ko"), "aQtjZAz2UFAnBlsT"),
    (_v("phonon-kyungmin", "경민 (남, 로컬)", "M", "ko"), "QXVwBfAKlTCQJyrp"),
]
PHONON_VOICES = [v for v, _ in PHONON]
PHONON_EMBEDDINGS: dict[str, str | None] = {v.id: emb for v, emb in PHONON}
BY_ID: dict[str, Voice] = {v.id: v for vs in VOICES.values() for v in vs}
BY_ID.update({v.id: v for v in PHONON_VOICES})


def is_phonon(voice_id: str) -> bool:
    return voice_id in PHONON_EMBEDDINGS


def korean_choices(phonon_enabled: bool) -> list[Voice]:
    return VOICES["ko"] + (PHONON_VOICES if phonon_enabled else [])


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


def edge_substitute(voice_id: str) -> str:
    """Phonon이 꺼져 있거나 실패했을 때 대신 읽을, 성별이 같은 Edge 한국어 목소리."""
    return DEFAULT_BY_GENDER[BY_ID[voice_id].gender]["ko"]


def fallback_for(voice_id: str) -> str | None:
    if is_phonon(voice_id):
        return edge_substitute(voice_id)
    gender = BY_ID[voice_id].gender if voice_id in BY_ID else "F"
    fb = FALLBACK_BY_GENDER[gender]
    return None if fb == voice_id else fb
