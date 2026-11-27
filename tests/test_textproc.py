from ttsbot.textproc import TRUNCATED, normalize, prepare


def segs(text, **kw):
    return [(s.text, s.lang) for s in prepare(text, **kw)]


# ── 정리 ──────────────────────────────────────────────────


def test_jamo_is_converted_to_syllables():
    # Edge TTS는 낱자모만 있으면 음성을 돌려주지 않는다 (MeloTTS는 KeyError로 죽었다).
    assert normalize("ㅋㅋㅋㅋㅋㅋ") == "크크크"
    assert normalize("ㅎㅇ") == "하이"
    assert normalize("ㅇㅋ 알겠어") == "오케이 알겠어"
    assert normalize("ㅠㅠ") == ""
    assert normalize("배고파ㅠㅠ") == "배고파"


def test_no_standalone_jamo_left():
    for text in ["ㄱㄴㄷㄹㅁㅂㅅ", "ㅋㅎㅋ ㅏㅑ ㄳ", "와ㄷㄷ 대박", "ㅁㅊㅋㅋ"]:
        out = normalize(text)
        assert not any("ㄱ" <= ch <= "ㅣ" for ch in out), (text, out)


def test_mentions_emoji_markdown():
    assert normalize("@철수 #일반 안녕") == "철수 일반 안녕"
    assert normalize("좋아 <:pepe_happy:1234567890>") == "좋아 pepe happy"
    assert normalize("굿 👍🏻✨") == "굿"
    assert normalize("🎉🎉") == ""
    assert normalize("**굵게** _기울임_ `코드조각`") == "굵게 기울임 코드조각"
    assert normalize("!!!???") == ""


def test_repeats_and_fullwidth():
    assert normalize("와아아아아아") == "와아아아"
    assert normalize("하하하하하하하") == "하하하"
    assert normalize("ＡＢＣ！") == "ABC!"


def test_truncation_marker():
    text = "가나다라마바사" * 10
    assert normalize(text, max_chars=50) == text[:50] + "\n" + TRUNCATED


# ── 언어 판별 ─────────────────────────────────────────────


def test_basic_languages():
    assert segs("안녕하세요") == [("안녕하세요", "ko")]
    assert segs("Nice to meet you!") == [("Nice to meet you!", "en")]
    assert segs("今夜一緒にゲームしませんか？") == [("今夜一緒にゲームしませんか?", "ja")]
    assert segs("今晚有人一起玩游戏吗？") == [("今晚有人一起玩游戏吗?", "zh")]
    assert segs("Merci beaucoup") == [("Merci beaucoup", "en")]  # 다국어 영어 목소리가 프랑스어로 읽는다


def test_latin_inside_korean_stays_korean():
    assert segs("ok 알겠어") == [("ok 알겠어", "ko")]
    assert segs("LOL 진짜?") == [("LOL 진짜?", "ko")]
    assert segs("I love 김치") == [("I love 김치", "ko")]


def test_mixed_messages_split_by_language():
    assert segs("안녕! Nice to meet you. 반가워요") == [
        ("안녕!", "ko"),
        ("Nice to meet you.", "en"),
        ("반가워요", "ko"),
    ]
    assert segs("すごい！ 대박") == [("すごい!", "ja"), ("대박", "ko")]
    assert segs("すごい대박") == [("すごい", "ja"), ("대박", "ko")]  # 붙어 있어도 나눈다


def test_han_only_text():
    # 짧은 한자만 있는 글은 서버 설정을 따른다.
    assert segs("草") == [("草", "ja")]
    assert segs("了解", han_lang="zh") == [("了解", "zh")]
    assert segs("東京") == [("東京", "ja")]
    # 4자 이상이거나 중국어 전용 글자가 있으면 중국어.
    assert segs("我爱你") == [("我爱你", "zh")]
    assert segs("今天天气很好") == [("今天天气很好", "zh")]
    # 한글·가나 문장 속 한자는 그 문장 언어로.
    assert segs("東京 가고 싶다") == [("東京 가고 싶다", "ko")]
    assert segs("東京に行きたい") == [("東京に行きたい", "ja")]


def test_placeholders_follow_language():
    assert segs("https://example.com") == [("링크", "ko")]
    assert segs("check this https://x.com") == [("check this link", "en")]
    assert segs("이거 봐 https://x.com") == [("이거 봐 링크", "ko")]
    assert segs("これ見て https://x.com") == [("これ見て リンク", "ja")]
    assert segs("```code```") == [("코드", "ko")]
    long_en = "This is a long English sentence. " * 10
    out = segs(long_en, max_chars=60)
    assert out[-1][1] == "en" and out[-1][0].endswith("and so on")


def test_numbers_and_unreadable():
    assert segs("123") == [("123", "ko")]
    assert segs("오늘 3시") == [("오늘 3시", "ko")]
    assert segs("!!!") == []
    assert segs("🎉") == []
    assert segs("") == []


def test_long_text_is_split_into_sentences():
    out = segs("방금 올린 링크 확인해 주세요. 내일 회의는 세 시로 옮겼습니다.")
    assert out == [("방금 올린 링크 확인해 주세요.", "ko"), ("내일 회의는 세 시로 옮겼습니다.", "ko")]
    assert segs("안녕. 오늘 저녁에 같이 게임 하실 분?") == [("안녕. 오늘 저녁에 같이 게임 하실 분?", "ko")]
    assert segs("첫 줄입니다\n둘째 줄입니다") == [("첫 줄입니다", "ko"), ("둘째 줄입니다", "ko")]
