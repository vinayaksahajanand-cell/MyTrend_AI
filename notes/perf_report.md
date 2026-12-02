# GPU performance validation report

Runs: 9 listed, 9 OK, 0 not OK (none)

## MEASURED: renders (worker command, 10 s clip, 300 frames; warm-up excluded)

| tier | pixel boost | threads | mask | n | processing s (mean, min-max) | total s (mean) | GPU mem peak MiB (max) | GPU mem avg MiB | GPU util peak % |
|---|---|---|---|---|---|---|---|---|---|
| 1080 | off | 8 | box | 2 | 36.9 (36.7-37.1) | 42.5 | 7773 | 3105 | 56 |
| 1080 | on | 16 | box | 2 | 49.9 (49.2-50.5) | 55.8 | 12579 | 5436 | 80 |
| 1080 | on | 8 | box | 2 | 40.5 (40.2-40.8) | 46.2 | 7675 | 3729 | 97 |
| 720 | on | 16 | box | 1 | 43.4 (43.4-43.4) | 49.3 | 12477 | 5058 | 84 |
| 720 | on | 8 | box | 1 | 33.0 (33.0-33.0) | 38.4 | 7563 | 3531 | 97 |

Warm-up W (discarded): processing 40.59 s, total 46.6 s.

## Comparison with the earlier baselines (MEASURED on other Pods; the Pod and the pipeline differ, read with care)

| baseline | processing s | total s | GPU mem peak MiB |
|---|---|---|---|
| Session 5, 1080p, Config B (WITH enhancer), 300 frames | 44.8-47.4 | 52.0-59.1 | 8023-8903 |
| Session 5, 720p, Config B (WITH enhancer), 300 frames | 37.3-37.8 | 44.2-45.1 | 8111-8587 |
| Quick Q1, 1080p, worker pipeline (swapper only, box), 280 frames | 32.6 | 37.1 | 7601 |
| Gate 2A, 496x496, worker pipeline, 138 frames | 16.4 | 20.8-23.1 | 7012 |

## Decisions by the pre-agreed rules

* **Pixel Boost 512** (B vs in-session control A, 1080p): processing +9.8 % (36.9 -> 40.5 s), GPU memory peak 7675 MiB (-98 MiB vs control) -> **KEEP**
* **16 threads** vs 8: 1080p -23.1 %, 720p -31.7 % faster; PSNR of the pairs: threads16_vs_8_1080_a inf dB, threads16_vs_8_1080_b inf dB, threads16_vs_8_720 inf dB -> **KEEP 8**
* **Fast checker** on the Pod CPU: default 21.0 s, --fast 12.3 s (41.6 % faster); verdict lines identical: yes -> **CONFIRMED**

Pod hardware (MEASURED): nproc=96 | model name	: Intel(R) Xeon(R) Gold 6342 CPU @ 2.80GHz | NVIDIA A40, 595.112.07, 46068 MiB, 1740 MHz, 300.00 W

Worker jobs: UNKNOWN (no perf_jobs_report.json)

## Cost

ESTIMATE (not the bill): ESTIMATE (not the bill): Pod clock 1352s at the end of the batch, $0.2216 at $0.59/h; the billed amount comes from the RunPod billing page after you press Stop.
Confirmed billed amount: UNKNOWN (pass --billed after reading the billing page)
Per-render processing-only cost at $0.59/h (ESTIMATE): 1080/PBoff/T8: $0.0060; 1080/PBon/T16: $0.0082; 1080/PBon/T8: $0.0066; 720/PBon/T16: $0.0071; 720/PBon/T8: $0.0054
