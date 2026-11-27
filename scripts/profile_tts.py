"""MeloTTS 한국어 합성 단계별 시간 측정.

단계: 문장 분리 → g2p(clean_text) → BERT(get_bert) → enc_p → sdp/dp → flow → dec(보코더)
사용법: OMP_NUM_THREADS=4 .venv/bin/python scripts/profile_tts.py
"""
import time
from collections import defaultdict

import torch

import melo.api as api
import melo.utils as mutils
from melo.api import TTS

TIMES: dict[str, float] = defaultdict(float)


def timed(name, fn):
    def wrapper(*args, **kwargs):
        t = time.perf_counter()
        try:
            return fn(*args, **kwargs)
        finally:
            TIMES[name] += time.perf_counter() - t

    return wrapper


# melo.utils는 clean_text, get_bert를 이름으로 import하므로 그쪽을 바꾼다.
mutils.clean_text = timed("g2p", mutils.clean_text)
mutils.get_bert = timed("bert", mutils.get_bert)
api.split_sentence = timed("split", api.split_sentence)

SENTENCES = [
    "안녕하세요.",
    "오늘 저녁에 같이 게임 하실 분?",
    "방금 올린 링크 확인해 주세요. 내일 회의는 오후 세 시로 옮겼습니다.",
    "디스코드 텍스트 채널의 메시지를 음성 채널에서 한국어로 읽어 주는 봇을 시험하고 있습니다. "
    "문장이 길어지면 합성 시간이 얼마나 늘어나는지 확인하려고 일부러 길게 썼어요.",
]
STAGES = ["split", "g2p", "bert", "enc_p", "sdp", "dp", "flow", "dec"]


def main() -> None:
    print(f"torch threads={torch.get_num_threads()}")
    model = TTS(language="KR", device="cpu")
    net = model.model
    for name in ("enc_p", "sdp", "dp", "flow", "dec"):
        mod = getattr(net, name)
        mod.forward = timed(name, mod.forward)
    spk = list(model.hps.data.spk2id.values())[0]
    sr = model.hps.data.sampling_rate

    for t in SENTENCES:  # 워밍업
        model.tts_to_file(t, spk, None, quiet=True)

    rows = []
    for t in SENTENCES:
        TIMES.clear()
        start = time.perf_counter()
        audio = model.tts_to_file(t, spk, None, quiet=True)
        total = time.perf_counter() - start
        rows.append((len(t), total, len(audio) / sr, dict(TIMES)))

    head = f"{'길이':>4} {'전체':>6} {'음성':>6} " + " ".join(f"{s:>6}" for s in STAGES) + "  기타"
    print(head)
    sums = defaultdict(float)
    for n, total, audio_s, st in rows:
        other = total - sum(st.get(s, 0) for s in STAGES)
        cells = " ".join(f"{st.get(s, 0):6.2f}" for s in STAGES)
        print(f"{n:4d}자 {total:6.2f} {audio_s:6.2f} {cells} {other:5.2f}")
        for s in STAGES:
            sums[s] += st.get(s, 0)
        sums["기타"] += other
        sums["전체"] += total
    print("\n전체 대비 비율(4문장 합계)")
    for s in STAGES + ["기타"]:
        print(f"  {s:6s} {sums[s]:6.2f}초  {sums[s] / sums['전체'] * 100:5.1f}%")


if __name__ == "__main__":
    main()
