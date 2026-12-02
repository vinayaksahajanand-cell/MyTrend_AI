2026-12-02: the Pod (06a2r12johmaf2) was stopped by the owner while the log download was still running (time cap). These files were NOT downloaded:
verify_perf.csv, verify_status.txt, outputs_sha256.txt, jobs/* (job report, cost log). psnr.csv in this folder is TRANSCRIBED by hand from the Pod's console output printed
in the session (5 rows, values exactly as printed). The 9 videos in out/perf were verified locally against the sha256 column of metrics_ALL.csv (all 9 match).
Worker job 1 (console line): failed in 58.4 s, stages {"facefusion_processing": 39.88, "output_check": 13.048, "photo_download": 0.001, "photo_validate": 0.148, "render": 45.2, "render_overhead": 5.32, "template_verify": 0.02}; PERF_JOBS_ABORTED reason="job 1 ended failed (OUTPUT_INVALID)".
