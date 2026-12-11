# EDWISE patch 6: proxy-hop correction (Render = 2) + a lock-out check that diagnoses the cause

Apply after patches 1-5: `git apply --3way --whitespace=nowarn edwise-security-batch-6.patch` (or unzip over the repo root),
then `python -m pytest tests -q`.

## 1. The finding in the patch 5 report, and a correction of mine
Render's traffic reaches the app through **two** proxies (Cloudflare, then Render's ingress), so the right-most `X-Forwarded-For`
entry is a Cloudflare edge address and the real client is the second from the right. With `TRUSTED_PROXY_HOPS=1` the app keyed all
rate limits on that edge address, which (a) rotates between requests, so the 5-failure lock-out can be dodged, and (b) is shared by
unrelated visitors, so one person's failures count against others. I had written that Render has "exactly one proxy" (in
`config.py`, the README and the notes) and that the smoke lock-out check "passes in either case". Both were wrong; the check caught the
problem, and the comments/docs are corrected here.

**Do now:** Render -> Environment -> `TRUSTED_PROXY_HOPS=2`, save and deploy. Then:
1. One failed sign-in, then one with `-H "X-Forwarded-For: 1.2.3.4"`. In the Render log both `security event=login_failed` lines must
   show `ip=<your address>`, and `xff="..."` must look like `1.2.3.4, <your address>, <Cloudflare address>` (the second case) -
   your address is second from the right.
2. Re-run `python scripts/smoke_test.py --api ... --frontend ... --skip-413`: the lock-out check must now PASS on every run.

What was and was not exposed while it was `1`: passwords are still bcrypt-hashed and every attempt still needed the right password, so this
was not an authentication bypass - but the per-IP lock-out was weaker than intended and could lock out unrelated people sharing an
edge address. To look back: in the Render log filter `login_failed` and look for bursts for one `user_tag`; a handful is normal.

## 2. What changed
- `core/config.py`: the comment now states the per-platform values (Render 2, bundled nginx 1, direct/local 0) and what too low / too high means.
- Security log lines for `login_failed`, `claim_failed`, `password_change_failed` and `rate_limited` now include `xff="..."`, the raw header as
  received (sanitised: only IP-list characters, capped at 200, so it cannot forge log lines). One line is enough to count the proxies and
  to notice if Render ever changes its chain.
- `scripts/smoke_test.py`: the lock-out check runs two probes (plain and forged `X-Forwarded-For`) and says which case it is:
  both fail -> hop count too LOW; only the forged one fails -> too HIGH; both pass -> OK.
  It passes consistently only when the count is right, but it cannot prove the logged address is *yours* (a wrong but "sticky" count can
  still pass), so the log check above stays authoritative. Verified here against a simulated Cloudflare + Render chain: hops 1 -> FAIL
  (too low), hops 2 -> PASS, hops 3 -> FAIL (too high).
- README, `.env.example`, POST_DEPLOY_CHECKLIST: Render value 2 and the `xff` reading rule.
- Tests: `test_forwarded_for_is_safe_to_log` (unit).

## 3. Still open
Startup-log check, persistence-across-redeploy check, browser CSP check (all manual, from your report). Alembic migrations,
`react-router-dom` v7 upgrade, object-storage option, hash verification for model files.
