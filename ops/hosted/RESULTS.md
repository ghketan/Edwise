# Edwise hosted staging rehearsal

Recorded on 2026-12-21 UTC. The environment contains only generated school records and test identities. The API runs as one process in a free Render Docker instance in Ohio with a separate Neon PostgreSQL 16 project in the same region. The frontend is the [staging Pages project](https://edwise-school-staging.pages.dev/login).

## TLS and readiness

The Pages and [Render staging API](https://edwise-school-staging-api.onrender.com/ready) both negotiated TLS 1.3 and passed certificate and hostname verification, HTTP-to-HTTPS upgrade, and HSTS checks. The Pages CSP permits requests to the staging API. The API passed readiness after migrations, accepted the configured Pages origin, denied the demo origin, restricted metrics and prediction routes, and returned the school-mode privacy notice.

The first Render startup failed with `sslrootcert=system`. Redeploying `e0e6bc5` with the explicit Docker CA bundle succeeded. The operator verified TLS 1.3 with `sslmode=verify-full` for both PostgreSQL projects using a trusted PEM bundle.

## Hosted load

The workload used six mixed rounds at each concurrency level, with 30 students per class. All clients used the HTTPS Render endpoint and authenticated synthetic staff accounts. Times include successful and failed requests. The pool wait value is the upper bound of the p95 histogram bucket. Observed peak connections were sampled rather than continuous.

| Pool | Staff | HTTP 200 | HTTP 500 | Sampled peak | Pool acquisition p95 bucket | CSV import p95 | Excel export p95 | Attendance p95 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 5 retained + 5 overflow | 12 | 57 | 15 | 10 / 10 | 5 s | 9.51 s | 12.04 s | 11.86 s |
| 5 retained + 5 overflow | 18 | 60 | 48 | 10 / 10 | 5 s | 9.43 s | 13.73 s | 10.23 s |
| 12 retained + 6 overflow | 12 | 72 | 0 | 16 / 18 | 1 s | 9.41 s | 12.53 s | 11.05 s |
| 12 retained + 6 overflow | 18 | 100 | 8 | 18 / 18 | 5 s | 16.70 s | 18.30 s | 16.71 s |

The first run saturated the connection pool even at the 12-staff target. One metrics scrape failed during that phase. The application returned HTTP 500 for CSV imports, exports and attendance requests. The existing generic error logs omit the exception type, so the records establish saturation and errors during the same windows without identifying the exact exception behind every response.

The same image ran against a fresh database with 16 retained and 8 overflow connections. Render logged a five-second HTTP health-check timeout at 11:05 UTC and reported recovery at 11:06 UTC. The operator received HTTP 502 from `/metrics` and `/ready`. PostgreSQL retained 3,420 attendance rows and 840 marks. The load tool aborted during a metrics scrape before it wrote the request summary. It now retains completed request counts when the final scrape fails. This comparison did not pass the capacity rehearsal.

The 18-connection pool completed every request at 12 staff. At 18 staff, four CSV imports and four exports failed. Each phase lost one metrics scrape. Direct PostgreSQL sampling observed at most 18 connections besides the sampler in 31 observations. The measured 12-staff response p95 still ranged from 9.41 to 12.53 seconds, above the release monitor's three-second warning threshold. The 12 + 6 configuration is the current synthetic staging setting. The hosted capacity gate stays open.

## External alert delivery

Prometheus observed a controlled readiness-probe failure while the Render API remained available. The repository's `EdwiseUnavailable` rule fired after the two-minute hold and cleared when the probe resumed checking the live HTTPS endpoint. Alertmanager reports two successful webhook notifications and zero failures. Both entries appeared in the private Cloudflare Worker Events view.

| Alert state | Recorded in Cloudflare (UTC) | Alert start (UTC) | Alert end (UTC) |
| --- | --- | --- | --- |
| `firing` | 10:51:34.234 | 10:51:25.974 | — |
| `resolved` | 10:51:41.767 | 10:51:25.974 | 10:51:35.974 |

The temporary Prometheus and Alertmanager processes were stopped after verification. The Worker continues to use its encrypted token and rejects the retired token.

## Off-host restore

The independent PostgreSQL 16 recovery project is provisioned and the empty `edwise_restore_rehearsal` database is reachable over verified TLS. A synthetic datesheet uploaded to the comparison environment was retrievable by the MFA-authenticated operator, and anonymous retrieval returned HTTP 401. The operator prepared a 207,221-byte PostgreSQL 16 archive of that comparison database, checked its archive listing, and recorded SHA-256 checksums for the archive and nine source tables. The off-host upload and restore remain pending Cloudflare R2 activation in the account checkout.
