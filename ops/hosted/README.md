# Hosted Edwise staging

This rehearsal uses synthetic records only. Use separate services and credentials for staging, and select the Git commit with green checks before preparing those services. The [school release runbook](../../docs/SCHOOL_RELEASE.md) covers the broader launch.

See the [hosted rehearsal results](RESULTS.md) for the latest measured checks and outstanding items.

## Provision the staging services

1. Create a separate Render web service from the root Dockerfile. Use the intended school runtime size for the measured run, select the approved commit and set the health check to `/ready`. Use the school-mode settings from the release runbook. Set `SCHOOL_NAME=Edwise Synthetic Staging` and supply a staging-specific notice and contact. The free staging Blueprint uses one API process, pool size 12 and overflow 6, as measured in the hosted rehearsal. Use 5 + 5 to repeat the original baseline. Confirm actual proxy hops on this service and record any changes.
2. Create a new Neon PostgreSQL 16 project and database named `edwise_staging`. Use its direct connection with a trusted CA and `sslmode=verify-full` for migration, seeding and backup. Keep the source and recovery projects distinct. Use new credentials and leave the database empty until startup has completed migrations.
3. Create a separate Cloudflare Pages project for the frontend. Use the repository root, Node 24 LTS, `npm --prefix frontend ci && npm --prefix frontend run build && cp ops/hosted/staging-privacy.html frontend/dist/staging-privacy.html`, and the `frontend/dist` output. Use `VITE_SHOW_DEMO=false`, the same timezone as the API, and the actual staging API HTTPS origin plus `/api/v1` for `VITE_API_URL`. Set the API's `ALLOWED_ORIGINS` to the actual staging frontend origin. Verify that both HTTPS services are reachable through the intended staging access policy.
4. Select a private Cloudflare R2 bucket for staging backups and a separate destination for test alerts. Set up only operator access to R2, keep public bucket access disabled, and record the selected storage retention. Confirm that the alert recipient controls the test destination before sending the alert. Keep all service credentials in the provider secret stores.

Provider setup references are [Render web services](https://render.com/docs/web-services), [Neon projects](https://neon.com/docs/manage/projects), [Cloudflare Pages Git integration](https://developers.cloudflare.com/pages/configuration/git-integration/), and [R2 bucket access](https://developers.cloudflare.com/r2/buckets/public-buckets/).

In the Render Docker service, use `sslrootcert=/etc/ssl/certs/ca-certificates.crt` in the direct Neon connection string. The bundled libpq failed to verify the hosted certificate with `sslrootcert=system`. On Windows, point `sslrootcert` or `PGSSLROOTCERT` at a trusted PEM bundle on the operator machine. Confirm the negotiated protocol from the client with `psql`'s `\conninfo` or psycopg2's `connection.info.ssl_attribute("protocol")`. Neon terminates TLS in its proxy, so PostgreSQL's `pg_stat_ssl` describes only the connection behind that proxy. See [Neon's secure connection guide](https://neon.com/docs/connect/connect-securely).

For a bounded free-tier rehearsal, import the [Render Blueprint](render-staging.yaml) as a new Blueprint using the staging branch and path `ops/hosted/render-staging.yaml`. It creates only the new API service and places it in Ohio with the Neon staging database. The Blueprint uses the separate Edwise Pages origin and its [synthetic-data privacy notice](https://edwise-school-staging.pages.dev/staging-privacy.html). Supply the direct Neon staging connection, staging credentials and proxy hops when prompted. The blueprint leaves Git-triggered service deploys disabled so the exercise can use a reviewed revision. Render's free instance hours are shared per workspace. Check the remaining hours before testing and stop external probes when the rehearsal ends so the public demo retains its existing allocation. See the [Blueprint setup guide](https://render.com/docs/infrastructure-as-code) and [free instance allowances](https://render.com/docs/free#free-instance-hours).

## Measure the deployed build

Install `backend/requirements-dev.txt` in the operator environment. Run the commands below from the repository root. In this shell example, `STAGING_FRONTEND` and `STAGING_API` contain the actual HTTPS origins with no trailing path, and `FIXTURE` points to a new credential file outside the repository in an operator-only directory.

```sh
python -m ops.hosted.verify_https --frontend "$STAGING_FRONTEND" --api "$STAGING_API"
python -m ops.hosted.seed_staging --frontend "$STAGING_FRONTEND" --api "$STAGING_API" --fixture "$FIXTURE"
python -m ops.hosted.run_load --frontend "$STAGING_FRONTEND" --api "$STAGING_API" --fixture "$FIXTURE" --timezone Asia/Kolkata
```

The seed requires the staging database connection in the operator environment and refuses to run on an existing roster. It creates 18 synthetic classes of 30 pupils and staff with enrolled MFA. The load driver sends six mixed rounds at 12 staff and six at 18 staff, through the supplied HTTPS API. It expects successful saves, the right number of rows per request and valid Excel responses. Its reports contain statuses, latency and pool observations. A run writes to that fixture. Start another fresh fixture before repeating a comparison.

Load `EDWISE_STAGING_METRICS_TOKEN` from the secret store. If metrics are private, use `--metrics` with an authorized metrics origin or an operator-only tunnel on loopback. Keep the application and effective pool settings stable during each run. Use Prometheus for finer pool-wait percentiles, and capture API memory and database total connections separately from the hosting provider. The driver's histogram percentile is an upper bucket boundary and its peak connection count comes from samples. Compare at the same worker count and build, and keep the sum of worker pool limits within the database's connection budget with room for operations. Follow the [12- and 18-staff acceptance procedure](../../docs/SCHOOL_RELEASE.md#phase-4--operations-and-recovery).

## Recover a backup from R2

1. Pause writes to the synthetic staging database for the checksum comparison. Use protected libpq settings for the source, including `PGSSLMODE=verify-full` and a trusted CA bundle. Use PostgreSQL 16 clients and take a baseline snapshot.

   ```sh
   python -m ops.hosted.snapshot_db --output source-snapshot.json
   python scripts/backup.py "$PRIVATE_BACKUP_DIR"
   ```

2. Set `ARCHIVE` to the generated dump path and `BACKUP_URI` to the approved R2 object in the private bucket. Record a SHA-256 checksum of that dump. Upload through the account's R2 S3 endpoint using a scoped credential. Download into a clean operator-only directory and compare the two hashes. Use the downloaded object for recovery. Promote the backup age marker only after the off-host copy has been verified.

   ```sh
   aws --endpoint-url "$R2_ENDPOINT" s3 cp "$ARCHIVE" "$BACKUP_URI"
   aws --endpoint-url "$R2_ENDPOINT" s3 cp "$BACKUP_URI" "$DOWNLOADED_ARCHIVE"
   sha256sum "$ARCHIVE" "$DOWNLOADED_ARCHIVE"
   ```

3. Point libpq at the independent recovery project. Pre-create an empty database with an `edwise_restore_` prefix, leave `PGDATABASE` set to an administrative database and restore explicitly into the recovery target. Then set `PGDATABASE` to the restored database to compare against the source snapshot.

   ```sh
   python scripts/backup.py "$DOWNLOADED_ARCHIVE" --restore-into "$RECOVERY_DATABASE"
   PGDATABASE="$RECOVERY_DATABASE" python -m ops.hosted.snapshot_db --output restored-snapshot.json --compare source-snapshot.json
   ```

4. Boot a disposable school-mode API against the restored database. Use the staging MFA key from its separately protected location. Recheck staff MFA, authorized file download, attendance, marks and export. Record the time from retrieval through recovery and separate it from any provisioning time. Test managed point-in-time recovery independently if it is part of the selected plan.

See the [R2 security reference](https://developers.cloudflare.com/r2/reference/data-security/) and [libpq TLS settings](https://www.postgresql.org/docs/16/libpq-ssl.html).

## Exercise external alerts

Use the separate [Cloudflare Worker](alert-receiver/) to display delivered alerts in the private Workers Logs dashboard. The public HTTPS receiver accepts only authenticated staging webhooks. It records the alert name, firing or resolved state, and timestamps. Credentials, annotations and host labels stay out of its logs. Deploy the staging Worker after signing into the intended Cloudflare account and set a random `ALERT_RECEIVER_TOKEN` through Workers Secrets. The Worker refuses delivery until this secret is set.

For a Git-connected Worker, set the project name to `edwise-staging-alert-log`, the production branch to `codex/hosted-staging`, and the build root to `ops/hosted/alert-receiver`. Run `node --test receiver.test.mjs` as the build command and `npx --yes wrangler@4.176.0 deploy` as the deploy command. Building at the repository root makes Workers Builds try to install the unrelated Python API dependencies.

Keep the Prometheus scrape private and use its bearer credential. Probe the staging API's HTTPS `/ready` endpoint and name the probe scrape job `edwise-ready` so the [existing rules](../alerts.yml) use the correct signal. Set `global.external_labels.edwise_environment=edwise-synthetic-staging` on the staging Prometheus instance.

Add a dedicated resolved-enabled webhook receiver on the staging Alertmanager. Replace the host with the actual Worker hostname and mount the matching token in a file readable by Alertmanager.

```yaml
receivers:
  - name: edwise-staging-worker
    webhook_configs:
      - url: https://staging-alert-worker.example.invalid/alerts
        send_resolved: true
        http_config:
          authorization:
            credentials_file: /run/secrets/edwise-staging-alert-receiver
```

Route only the staging label to this receiver. Induce and recover a controlled outage of the synthetic staging readiness probe. In Cloudflare, open the Worker's Observability logs and find `edwise_staging_alert` entries for `EdwiseUnavailable` with both `firing` and `resolved` states and the same `startsAt` timestamp. Record those entries as evidence. A local receiver or HTTP 204 response alone does not verify that the messages appeared in the external log. See [Workers Logs](https://developers.cloudflare.com/workers/observability/logs/workers-logs/), [Workers Secrets](https://developers.cloudflare.com/workers/configuration/secrets/) and [Alertmanager configuration](https://prometheus.io/docs/alerting/latest/configuration/).
