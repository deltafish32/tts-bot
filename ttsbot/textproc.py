"""디스코드 메시지를 읽을 조각(Segment)으로 바꾼다.

흐름: 정리(normalize) → 문장 분리 → 문장 안에서 문자 종류로 언어 판별 → 같은 언어끼리 묶기
→ 링크·코드 같은 자리표시자를 그 언어의 단어로 바꾸기.

입력은 discord.Message.clean_content를 가정한다. 이 값은 이미
<@id> → @닉네임, <#id> → #채널이름 으로 바뀌어 있다.

언어 판별 규칙 (짧은 채팅에서 라이브러리보다 확실하고 지연이 없다)
- 한글이 있으면 한국어, 가나가 있으면 일본어
- 한자만 있으면 서버 설정(han_lang)에 따라 일본어 또는 중국어
- 알파벳만 있으면 영어(다국어 목소리가 다른 알파벳 언어도 읽는다)
- 한국어·일본어 문장 속의 알파벳·한자·숫자는 그 문장 언어로 읽는다 ("ok 알겠어"는 한국어)
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

URL_RE = re.compile(r"https?://\S+|www\.\S+", re.IGNORECASE)
CODE_BLOCK_RE = re.compile(r"```.*?```", re.DOTALL)
INLINE_CODE_RE = re.compile(r"`([^`]*)`")
SPOILER_RE = re.compile(r"\|\|.+?\|\|", re.DOTALL)
CUSTOM_EMOJI_RE = re.compile(r"<a?:(\w+):\d+>")
TIMESTAMP_RE = re.compile(r"<t:\d+(?::\w)?>")
RAW_MENTION_RE = re.compile(r"<(?:@[!&]?|#)\d+>")
MENTION_SIGN_RE = re.compile(r"(?<!\w)[@#](?=\S)")
MARKDOWN_RE = re.compile(r"[*_~>]+|^#{1,3}\s+|^-#\s+", re.MULTILINE)
EMOJI_RE = re.compile(
    "["
    "\U0001F000-\U0001FAFF"  # 그림 이모지 대부분
    "\U00002600-\U000027BF"  # 기호, 딩뱃
    "\U00002B00-\U00002BFF"  # 별, 화살표 등
    "\U0000FE00-\U0000FE0F"  # 변형 선택자
    "\U0000200D"  # ZWJ
    "\U000020E3"  # 키캡
    "\U000E0020-\U000E007F"  # 태그 문자
    "]+"
)
# 같은 글자가 4번 이상 반복되면 3번으로 줄인다 (ㅋㅋㅋㅋㅋㅋ → ㅋㅋㅋ).
REPEAT_RE = re.compile(r"(.)\1{3,}")
# 2글자 반복도 3번으로 줄인다 (하하하하하하 → 하하하).
REPEAT2_RE = re.compile(r"(..)\1{3,}")
SPACE_RE = re.compile(r"[ \t\r\f\v]+")
# 전각 영문·숫자·기호(ＡＢＣ！？)를 반각으로. NFKC는 한글 낱자모까지 바꿔 버려서 쓰지 않는다.
FULLWIDTH = {c: c - 0xFEE0 for c in range(0xFF01, 0xFF5F)}

HANGUL_RE = re.compile(r"[가-힣ㄱ-ㅣ]")
KANA_RE = re.compile(r"[\u3040-\u30ff\u31f0-\u31ff]")
HAN_RE = re.compile(r"[\u4e00-\u9fff\u3400-\u4dbf\uf900-\ufaff]")
LATIN_RE = re.compile(r"[A-Za-z\u00c0-\u024f]")
# 한글과 가나가 붙어 있으면(すごい대박) 사이를 띄워 서로 다른 조각으로 나눌 수 있게 한다.
HANGUL_KANA_EDGE_RE = re.compile(r"(?<=[가-힣])(?=[\u3040-\u30ff])|(?<=[\u3040-\u30ff])(?=[가-힣])")
# 소리 낼 글자가 하나도 없으면 읽지 않는다.
SPEAKABLE_RE = re.compile(r"[가-힣A-Za-z0-9\u00c0-\u024f\u3040-\u30ff\u4e00-\u9fff\u3400-\u4dbf]")
# 문장 끝: 마침표류 + 공백, 일본어·중국어 마침표류(공백 없어도), 줄바꿈
SENTENCE_END_RE = re.compile(r"(?<=[.!?…])\s+|(?<=[。！？])\s*|\n+")

# 자리표시자: 언어를 정한 뒤 그 언어의 단어로 바꾼다 (사용자 입력에 나올 일 없는 사용자 정의 영역 문자).
LINK, CODE, SPOILER, TRUNCATED = "\ue000", "\ue001", "\ue002", "\ue003"
PLACEHOLDER_WORDS = {
    LINK: {"ko": "링크", "en": "link", "ja": "リンク", "zh": "链接"},
    CODE: {"ko": "코드", "en": "code", "ja": "コード", "zh": "代码"},
    SPOILER: {"ko": "스포일러", "en": "spoiler", "ja": "ネタバレ", "zh": "剧透"},
    TRUNCATED: {"ko": "이하 생략", "en": "and so on", "ja": "以下省略", "zh": "以下省略"},
}
PLACEHOLDER_RE = re.compile("[" + "".join(PLACEHOLDER_WORDS) + "]")

# Edge TTS는 낱자모만 있으면 음성을 돌려주지 않는다. 읽기 전에 모두 음절로 바꾼다.
JAMO_RUN_RE = re.compile(r"[ㄱ-ㅣ]+")
# 자주 쓰는 초성 줄임말. 이 목록에 없으면 자음마다 'ㅡ'를 붙여 읽는다 (ㅋㅋ → 크크).
ABBREVIATIONS = {
    "ㅇㅇ": "응응",
    "ㅇㅋ": "오케이",
    "ㅎㅇ": "하이",
    "ㅂㅂ": "바이바이",
    "ㄱㄱ": "고고",
    "ㄴㄴ": "노노",
    "ㄷㄷ": "덜덜",
    "ㅅㄱ": "수고",
    "ㄱㅅ": "감사",
    "ㄳ": "감사",
    "ㅈㅅ": "죄송",
    "ㅊㅋ": "축하",
    "ㅇㅈ": "인정",
    "ㄹㅇ": "레알",
    "ㅁㅊ": "미친",
}
CHOSEONG = "ㄱㄲㄴㄷㄸㄹㅁㅂㅃㅅㅆㅇㅈㅉㅊㅋㅌㅍㅎ"
JUNGSEONG_EU = 18  # 'ㅡ'


# MeloTTS 한국어는 문장부호 변환이 꺼져 있어서 아래 목록 밖의 기호(; : " ( 등)를 만나면 KeyError로 죽는다.
MELO_SYMBOL_WORDS = {"%": " 퍼센트 ", "&": " 앤 ", "+": " 플러스 ", "=": " 는 ", "@": " 골뱅이 "}
MELO_TO_COMMA_RE = re.compile(r"[;:·/|]+")
MELO_QUOTE_RE = re.compile(r"[\"“”‘’`´]")
MELO_UNSUPPORTED_RE = re.compile(r"[^가-힣A-Za-z0-9 \n!?…,.'\-]")


def sanitize_for_melo(text: str) -> str:
    """한글 음절, 영문, 숫자, 공백과 MeloTTS가 아는 문장부호만 남긴다."""
    text = text.replace("...", "…")
    for sym, word in MELO_SYMBOL_WORDS.items():
        text = text.replace(sym, word)
    text = MELO_TO_COMMA_RE.sub(", ", text)
    text = MELO_QUOTE_RE.sub("", text)
    text = MELO_UNSUPPORTED_RE.sub(" ", text)
    return SPACE_RE.sub(" ", text).strip()


@dataclass(frozen=True)
class Segment:
    text: str
    lang: str  # "ko" | "en" | "ja" | "zh"


def _consonant_syllable(ch: str) -> str:
    idx = CHOSEONG.find(ch)
    if idx < 0:  # 모음이나 겹받침(ㄳ 등) 낱자는 소리 내지 않는다
        return ""
    return chr(0xAC00 + (idx * 21 + JUNGSEONG_EU) * 28)


def _replace_jamo(match: re.Match[str]) -> str:
    run = match.group(0)
    if run in ABBREVIATIONS:
        return ABBREVIATIONS[run]
    # ㅠㅠ, ㅜㅜ 같은 모음만 있는 묶음은 지운다.
    return "".join(_consonant_syllable(ch) for ch in run)


def normalize(text: str, max_chars: int = 200) -> str:
    """메시지 본문을 정리한다. 링크·코드 등은 자리표시자로 남긴다. 읽을 것이 없으면 빈 문자열."""
    text = unicodedata.normalize("NFC", text).translate(FULLWIDTH)
    text = CODE_BLOCK_RE.sub(f" {CODE} ", text)
    text = SPOILER_RE.sub(f" {SPOILER} ", text)
    text = INLINE_CODE_RE.sub(r"\1", text)
    text = URL_RE.sub(f" {LINK} ", text)
    text = CUSTOM_EMOJI_RE.sub(lambda m: f" {m.group(1).replace('_', ' ')} ", text)
    text = TIMESTAMP_RE.sub(" ", text)
    text = RAW_MENTION_RE.sub(" ", text)
    text = MARKDOWN_RE.sub("", text)
    text = MENTION_SIGN_RE.sub("", text)
    text = EMOJI_RE.sub(" ", text)
    text = REPEAT2_RE.sub(r"\1\1\1", text)
    text = REPEAT_RE.sub(r"\1\1\1", text)
    text = JAMO_RUN_RE.sub(_replace_jamo, text)
    text = HANGUL_KANA_EDGE_RE.sub(" ", text)
    # 문장 분리를 위해 줄바꿈은 남기고, 나머지 공백만 합친다.
    lines = [SPACE_RE.sub(" ", line).strip() for line in text.splitlines()]
    text = "\n".join(line for line in lines if line)
    if not SPEAKABLE_RE.search(text) and not PLACEHOLDER_RE.search(text):
        return ""
    if len(text) > max_chars:
        text = text[:max_chars].rstrip() + f"\n{TRUNCATED}"
    return text


def _token_class(token: str) -> str:
    if HANGUL_RE.search(token):
        return "ko"
    if KANA_RE.search(token):
        return "ja"
    if HAN_RE.search(token):
        return "han"
    if LATIN_RE.search(token):
        return "latin"
    return "neutral"  # 숫자, 기호, 자리표시자


# 중국어에만 쓰는 간체자·조사. 이런 글자가 있으면 한자만 있는 문장을 중국어로 본다.
ZH_ONLY_CHARS = set(
    "吗呢吧们这么爱说对还没过让给谢请问时间个来会为学东国长门话认识里样点开关买卖写读听见觉习书车电气欢迎"
    "边头现实发经两动应该别从进听妈钱块岁啊哪谁很"
)


def _han_only_lang(sentence: str, han_lang: str) -> str:
    """한자만 있는 문장의 언어. 일본어 문장은 거의 항상 가나를 포함하므로
    한자가 4자 이상 이어지거나 중국어 전용 글자가 있으면 중국어로 본다."""
    han = HAN_RE.findall(sentence)
    if len(han) >= 4 or any(c in ZH_ONLY_CHARS for c in han):
        return "zh"
    return han_lang  # 草, 了解, 東京 같은 짧은 글은 서버 설정을 따른다


def _sentence_runs(sentence: str, han_lang: str) -> list[tuple[str, str | None]]:
    """한 문장을 (텍스트, 언어) 묶음으로 나눈다. 언어를 정할 수 없으면 None."""
    tokens = sentence.split(" ")
    classes = [_token_class(t) for t in tokens]
    strong = {"ko", "ja"}
    if not strong & set(classes):
        if "han" in classes:
            lang: str | None = _han_only_lang(sentence, han_lang)
        elif "latin" in classes:
            lang = "en"
        else:
            lang = None
        return [(sentence, lang)]
    # 약한 토큰(한자, 알파벳, 숫자)은 앞의 강한 토큰 언어를, 없으면 뒤의 강한 토큰 언어를 따른다.
    langs: list[str] = []
    prev = None
    for c in classes:
        if c in strong:
            prev = c
        langs.append(c if c in strong else (prev or ""))
    nxt = None
    for i in range(len(langs) - 1, -1, -1):
        if classes[i] in strong:
            nxt = classes[i]
        elif not langs[i]:
            langs[i] = nxt or "ko"
    runs: list[tuple[str, str | None]] = []
    for tok, lg in zip(tokens, langs):
        if runs and runs[-1][1] == lg:
            runs[-1] = (f"{runs[-1][0]} {tok}", lg)
        else:
            runs.append((tok, lg))
    return runs


def _localize(text: str, lang: str) -> str:
    return PLACEHOLDER_RE.sub(lambda m: PLACEHOLDER_WORDS[m.group(0)][lang], text)


def segment(text: str, han_lang: str = "ja", min_len: int = 6) -> list[Segment]:
    """정리된 텍스트를 언어별 조각으로 나눈다.

    문장 단위로 나눠 두면 앞 조각을 재생하는 동안 다음 조각을 합성할 수 있다.
    같은 언어의 짧은 조각은 이어 붙여 합성 호출 횟수를 줄인다.
    """
    runs: list[tuple[str, str | None]] = []
    for sentence in SENTENCE_END_RE.split(text):
        sentence = sentence.strip() if sentence else ""
        if sentence:
            runs.extend(_sentence_runs(sentence, han_lang))
    # 언어를 못 정한 조각(숫자, 링크만 등)은 앞 조각의 언어를, 없으면 뒤 조각, 그래도 없으면 한국어.
    known = [lg for _, lg in runs if lg]
    fallback = known[0] if known else "ko"
    resolved: list[tuple[str, str]] = []
    for t, lg in runs:
        resolved.append((t, lg or (resolved[-1][1] if resolved else fallback)))

    merged: list[list[str]] = []
    for t, lg in resolved:
        if merged and merged[-1][1] == lg and len(merged[-1][0]) < min_len:
            merged[-1][0] = f"{merged[-1][0]} {t}"
        elif merged and merged[-1][1] == lg and len(t) < min_len:
            merged[-1][0] = f"{merged[-1][0]} {t}"
        else:
            merged.append([t, lg])
    out = []
    for t, lg in merged:
        t = _localize(t, lg)
        if SPEAKABLE_RE.search(t):
            out.append(Segment(t, lg))
    return out


def prepare(content: str, max_chars: int = 200, han_lang: str = "ja") -> list[Segment]:
    """메시지 본문 → 읽을 조각 목록. 읽을 것이 없으면 빈 목록."""
    text = normalize(content, max_chars)
    return segment(text, han_lang) if text else []
