"""Phonon(phonon-40m-ko) 한국어 합성 시간과 메모리 실측.

사용법: .venv/bin/python scripts/bench_phonon.py [출력 폴더] [스레드 수] [quant] [모델]
기본값: bench_out 2 q8 models/phonon-40m-ko
"""
import os
import resource
import sys
import time

import ptts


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
    # 숫자·기호 정규화 확인용
    "3시 30분에 15,000원짜리 피자 2판 시켰어요 ㅋㅋㅋ",
]


def main() -> None:
    args = sys.argv[1:] + [None] * 4
    out_dir = args[0] or "bench_out"
    threads = int(args[1] or 2)
    quant = args[2] or "q8"
    model = args[3] or os.path.join(os.path.dirname(__file__), "..", "models", "phonon-40m-ko")
    os.makedirs(out_dir, exist_ok=True)
    ptts.set_num_threads(threads)
    print(f"ptts {ptts.build_info()['version']}, threads={threads}, quant={quant}")
    print(f"시작 RSS: {rss_mb():.0f} MB")
    t = time.perf_counter()
    tts = ptts.TTS(model, lang="ko", quant=quant)
    print(f"로딩 {time.perf_counter() - t:.2f}초, RSS {rss_mb():.0f} MB")
    t = time.perf_counter()
    tts.synth("준비 완료.")
    print(f"첫 합성(워밍업) {time.perf_counter() - t:.2f}초")
    for i, text in enumerate(SENTENCES):
        times = []
        for _ in range(3):
            t = time.perf_counter()
            dur = tts.save(os.path.join(out_dir, f"{i}.wav"), text)
            times.append(time.perf_counter() - t)
        best = min(times)
        print(f"[{i}] {len(text):3d}자  오디오 {dur:5.2f}초  합성 최소 {best:.2f}초 / 중간 {sorted(times)[1]:.2f}초  "
              f"실시간 대비 {dur / best:4.1f}배")
    print(f"최대 RSS: {peak_mb():.0f} MB")


if __name__ == "__main__":
    main()
