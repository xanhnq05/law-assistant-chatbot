# Reusable Paired B7 OFF/ON Evaluation Runner (`run_paired_b7_eval.py`)

This evaluation runner works with `GOLDEN_V2_FREEZE.json` and any compatible JSON dataset following the same `cases` array schema without hardcoding case IDs or expected answers. Compatibility with the upcoming 60-case Golden v3 dataset schema is **not yet confirmed** until that dataset schema is finalized and frozen.

## Capabilities
- Configurable `--dataset`, `--case-ids`, `--groups`, `--limit`, `--assessments-path`, and versioned `--run-id`.
- Modes:
  - `--mode paired`: runs live B1–B6 once per case, saves a full typed B6 snapshot (`snapshots/<case_id>.snapshot.json`), and evaluates **B7 OFF** and **B7 ON** on the exact same B6 answer and admitted evidence receipt.
  - `--mode off` / `--mode on`: single-branch execution.
  - `--mode replay-snapshots`: replays saved typed B6 snapshots without calling B1–B6 again (supports `--offline-det-only` for zero-Groq deterministic regressions or live Judge replay). Historical snapshot B1–B6 timings are recorded separately (`historical_snapshot_b1_b6_ms`) and never reported as fresh replay latency (`b1_b6_ms: null`).
- Strict resume (`--resume`): validates `dataset_sha256`, `mode`, and `implementation_version` before skipping already-`COMPLETED` cases, refusing to mix incompatible runs. Tracks `session_groq_requests` separately from `cumulative_groq_requests`.
- Accurate B8 skip metrics: distinguishes `warn_b8_skipped` (all intentional WARN skips) from `useful_warn_b8_skipped` (computed strictly from `--assessments-path` independent annotations, otherwise `null`).
- Evaluation-only per-model sliding-window TPM pacing (`65s`, `6,200 TPM`), zero retries on HTTP 429, and full actual Groq HTTP request tracking across B2/B6/B7.
- Standard outputs in `--out-dir`: `manifest.json`, `cases/<id>.json`, `snapshots/<id>.snapshot.json`, `aggregate_metrics.json`, `case_comparison.csv`, and `report.md`.

## Example Commands (Inside `rag-service` Container)

### 1. Run Paired Evaluation on Selected Cases (e.g., Phase A / Future 60-Case Subset)
```bash
python3 /repo/evaluation/scripts/b7/run_paired_b7_eval.py \
  --dataset /repo/evaluation/golden/v2/GOLDEN_V2_FREEZE.json \
  --case-ids 07H-L1-06 07H-L2-02 07H-L3-04 07Q-S05 07H-L3-02 \
  --mode paired \
  --run-id d4-paired-run-1 \
  --max-groq-requests 27 \
  --out-dir /scratch/d4_paired
```

### 2. Resume After Quota Interruption (Skips Already-Completed Cases)
```bash
python3 /repo/evaluation/scripts/b7/run_paired_b7_eval.py \
  --dataset /repo/evaluation/datasets/golden_v3/GOLDEN_60_FREEZE.json \
  --mode paired \
  --resume \
  --run-id golden60-final-v1 \
  --max-groq-requests 180 \
  --out-dir /scratch/golden60_run
```

### 3. Replay Saved B6 Snapshots Offline (Zero Groq Calls)
```bash
python3 /repo/evaluation/scripts/b7/run_paired_b7_eval.py \
  --dataset /repo/evaluation/golden/v2/GOLDEN_V2_FREEZE.json \
  --mode replay-snapshots \
  --offline-det-only \
  --snapshots-dir /scratch/d4_paired/snapshots \
  --out-dir /scratch/d4_replay_offline
```
