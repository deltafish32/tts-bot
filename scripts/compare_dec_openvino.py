"""MeloTTS 보코더(dec)를 PyTorch와 OpenVINO(CPU, FP32)로 비교.

비교 대상
  A. PyTorch 원본 (weight norm 포함)
  B. PyTorch, weight norm 제거 (출력은 같고 매번 가중치를 다시 계산하지 않음)
  C. OpenVINO CPU FP32
사용법: OMP_NUM_THREADS=4 .venv/bin/python scripts/compare_dec_openvino.py [wav 출력 폴더]
"""
import copy
import os
import statistics
import sys
import time

import numpy as np
import openvino as ov
import soundfile
import torch

from melo.api import TTS

THREADS = int(os.environ.get("OMP_NUM_THREADS", "4"))
REPS = 3
SENTENCES = [
    "안녕하세요.",
    "오늘 저녁에 같이 게임 하실 분?",
    "방금 올린 링크 확인해 주세요. 내일 회의는 오후 세 시로 옮겼습니다.",
    "디스코드 텍스트 채널의 메시지를 음성 채널에서 한국어로 읽어 주는 봇을 시험하고 있습니다. "
    "문장이 길어지면 합성 시간이 얼마나 늘어나는지 확인하려고 일부러 길게 썼어요.",
]


def median_time(fn, reps=REPS) -> float:
    ts = []
    for _ in range(reps):
        t = time.perf_counter()
        fn()
        ts.append(time.perf_counter() - t)
    return statistics.median(ts)


def snr_db(ref: np.ndarray, out: np.ndarray) -> float:
    noise = np.sum((ref - out) ** 2)
    return float("inf") if noise == 0 else 10 * np.log10(np.sum(ref**2) / noise)


def main() -> None:
    out_dir = sys.argv[1] if len(sys.argv) > 1 else "dec_compare_out"
    os.makedirs(out_dir, exist_ok=True)
    torch.set_num_threads(THREADS)
    model = TTS(language="KR", device="cpu")
    net = model.model
    spk = list(model.hps.data.spk2id.values())[0]
    sr = model.hps.data.sampling_rate

    # 1. 실제 문장을 합성하면서 dec 입력(z, g)을 모은다.
    captured = []
    orig_forward = net.dec.forward

    def capture(x, g=None):
        captured.append((x.detach().clone(), g.detach().clone()))
        return orig_forward(x, g=g)

    net.dec.forward = capture
    for t in SENTENCES:
        model.tts_to_file(t, spk, None, quiet=True)
    net.dec.forward = orig_forward
    print(f"dec 입력 {len(captured)}개 수집 (문장 분리 결과 포함)")

    dec_a = net.dec.eval()
    dec_b = copy.deepcopy(dec_a)
    dec_b.remove_weight_norm()
    dec_b.eval()

    # 2. OpenVINO 변환 (길이 축은 동적)
    t = time.perf_counter()
    x0, g0 = captured[0]
    with torch.no_grad():
        ov_model = ov.convert_model(
            dec_b,
            example_input=(x0, g0),
            input=[("x", [1, x0.shape[1], -1]), ("g", [1, g0.shape[1], 1])],
        )
    core = ov.Core()
    compiled = core.compile_model(
        ov_model,
        "CPU",
        {"INFERENCE_NUM_THREADS": THREADS, "PERFORMANCE_HINT": "LATENCY", "INFERENCE_PRECISION_HINT": "f32"},
    )
    print(f"OpenVINO 변환+컴파일: {time.perf_counter() - t:.1f}초")
    req = compiled.create_infer_request()

    def run_ov(x, g):
        req.infer({"x": x.numpy(), "g": g.numpy()})
        return req.get_output_tensor(0).data.copy()

    # 3. dec 단독 비교
    print(f"\n[dec 단독, 중앙값 {REPS}회, 스레드 {THREADS}]")
    print(f"{'음성(초)':>8} {'A torch':>8} {'B torch-WN':>10} {'C OV':>7} {'C 첫호출':>8} {'A÷C':>5} {'SNR B':>7} {'SNR C':>7}")
    tot = {"A": 0.0, "B": 0.0, "C": 0.0, "audio": 0.0}
    with torch.no_grad():
        for x, g in captured:
            ref = dec_a(x, g=g).numpy()
            audio_s = ref.shape[-1] / sr
            t = time.perf_counter()
            out_c = run_ov(x, g)
            first_c = time.perf_counter() - t
            ta = median_time(lambda: dec_a(x, g=g))
            tb = median_time(lambda: dec_b(x, g=g))
            tc = median_time(lambda: run_ov(x, g))
            out_b = dec_b(x, g=g).numpy()
            tot["A"] += ta
            tot["B"] += tb
            tot["C"] += tc
            tot["audio"] += audio_s
            print(
                f"{audio_s:8.2f} {ta:8.2f} {tb:10.2f} {tc:7.2f} {first_c:8.2f} {ta / tc:5.2f} "
                f"{snr_db(ref, out_b):7.1f} {snr_db(ref, out_c):7.1f}"
            )
    a = tot["audio"]
    print(
        f"합계: 음성 {a:.2f}초 | A {tot['A']:.2f} ({tot['A'] / a:.2f}/음성초) | "
        f"B {tot['B']:.2f} ({tot['B'] / a:.2f}) | C {tot['C']:.2f} ({tot['C'] / a:.2f})"
    )

    # 4. 전체 파이프라인: dec만 OpenVINO로 교체
    def ov_forward(x, g=None):
        return torch.from_numpy(run_ov(x, g))

    print("\n[전체 합성, dec만 교체]")
    print(f"{'길이':>4} {'음성':>6} {'torch':>6} {'OV':>6} {'RTF torch':>9} {'RTF OV':>7}")
    for i, text in enumerate(SENTENCES):
        net.dec.forward = orig_forward
        torch.manual_seed(0)
        t = time.perf_counter()
        wav_t = model.tts_to_file(text, spk, None, quiet=True)
        tt = time.perf_counter() - t
        net.dec.forward = ov_forward
        torch.manual_seed(0)
        t = time.perf_counter()
        wav_o = model.tts_to_file(text, spk, None, quiet=True)
        to = time.perf_counter() - t
        audio_s = len(wav_o) / sr
        soundfile.write(os.path.join(out_dir, f"{i}_torch.wav"), wav_t, sr)
        soundfile.write(os.path.join(out_dir, f"{i}_openvino.wav"), wav_o, sr)
        print(f"{len(text):4d}자 {audio_s:6.2f} {tt:6.2f} {to:6.2f} {tt / audio_s:9.2f} {to / audio_s:7.2f}")
    net.dec.forward = orig_forward


if __name__ == "__main__":
    main()
