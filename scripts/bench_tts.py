"""MeloTTS 한국어 합성 시간과 메모리 실측.

사용법: .venv/bin/python scripts/bench_tts.py [출력 폴더]
"""
import os
import resource
import sys
import time
import wave

import torch


def rss_mb() -> float:
    with open("/proc/self/status") as f:
        for line in f:
            if line.startswith("VmRSS:"):
                return int(line.split()[1]) / 1024
    return 0.0


def peak_mb() -> float:
    return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024


SENTENCES = [
    "안녕하세요.",
    "오늘 저녁에 같이 게임 하실 분?",
    "방금 올린 링크 확인해 주세요. 내일 회의는 오후 세 시로 옮겼습니다.",
    "디스코드 텍스트 채널의 메시지를 음성 채널에서 한국어로 읽어 주는 봇을 시험하고 있습니다. "
    "문장이 길어지면 합성 시간이 얼마나 늘어나는지 확인하려고 일부러 길게 썼어요.",
]


def main() -> None:
    out_dir = sys.argv[1] if len(sys.argv) > 1 else "bench_out"
    os.makedirs(out_dir, exist_ok=True)
    print(f"torch {torch.__version__}, threads={torch.get_num_threads()}")
    print(f"시작 RSS: {rss_mb():.0f} MB")

    t0 = time.perf_counter()
    from melo.api import TTS

    model = TTS(language="KR", device="cpu")
    speaker_ids = model.hps.data.spk2id
    spk = list(speaker_ids.values())[0]
    load_s = time.perf_counter() - t0
    print(f"화자: {dict(speaker_ids)}")
    print(f"모델 로딩: {load_s:.1f}초, RSS {rss_mb():.0f} MB, 최대 {peak_mb():.0f} MB")

    # 첫 합성은 워밍업(지연 로딩 포함)이라 따로 잰다.
    for rnd in ("워밍업", "본측정"):
        print(f"\n[{rnd}]")
        for i, text in enumerate(SENTENCES):
            path = os.path.join(out_dir, f"{rnd}_{i}.wav")
            t = time.perf_counter()
            model.tts_to_file(text, spk, path, speed=1.0, quiet=True)
            dt = time.perf_counter() - t
            with wave.open(path) as w:
                audio_s = w.getnframes() / w.getframerate()
            print(
                f"  {len(text):3d}자  합성 {dt:5.2f}초  음성 {audio_s:5.2f}초  "
                f"RTF {dt / audio_s:.2f}  RSS {rss_mb():.0f} MB"
            )

    print(f"\n프로세스 최대 RSS: {peak_mb():.0f} MB")


if __name__ == "__main__":
    main()
