# Benchmarks

No drift-study results exist yet. Nothing in this file is a performance or prevalence claim. See `docs/benchmark-methodology.md` for the intended method; it will be updated to 30-50 repositories across all supported profiles.

## Test baseline (not a benchmark)

| Item | Result |
|---|---|
| Date | 2026-11-02 |
| Hardware | Windows 11 Home, local developer machine (CPU/RAM not yet recorded) |
| ReproCheck | 0.1.0, commit f05286e plus uncommitted Phase 0 changes |
| Unit suite, Python 3.12 | 470 passed, 5 skipped, 42.6 s (first run) |
| Unit suite, Python 3.13 | 470 passed, 5 skipped, 79.0 s |
| Unit suite, Python 3.15 | 470 passed, 5 skipped, 113.7 s |
| Docker integration (`REPROCHECK_DOCKER_TESTS=1`) | 7 passed, 106.9 s, Docker Engine 29.8.2 |

Wall-clock times come from single runs, include `uv` environment setup for 3.13 and 3.15, and are not comparable across rows.

## Drift study (planned)

Selection manifest (URL, license, commit SHA), exclusion rules, tool version, image digests, resource limits and raw per-repo results will be committed before and alongside the table. Failures are re-run to measure flakiness. Negative and inconclusive results are published.
