# Private deployment

The GitHub workflow runs offline checks only. Keep private schedules in a trusted installation. The four files under `ops/workflow-templates` are examples for the production runner. Use one active set of jobs. Enable the news mirror only when an editorial branch exists. Supply the HTTPS site origin through `DAILY_SCAN_PRIVATE_ORIGIN` and a separate publishing secret through `DAILY_SCAN_PUBLISH_TOKEN`. The deployment uses the built-in owner workflow and a private reporting store. Never log response bodies or upload runtime artifacts.

## Worker

1. Bind private KV as `PRIVATE` and D1 as `ACCESS_DB`. Set `SITE_ORIGIN` to the exact HTTPS origin without a trailing slash and `ENABLE_ACCESS` to `yes`. Set independent 32-byte base64url secrets for `ACCESS_SESSION_SECRET` and `PUBLISH_TOKEN`. The latter matches the runner publishing secret. Configure `UPSTOX_ANALYTICS_TOKEN` only on the server.
2. Apply `share-key/schema.sql` to D1. Run `python share-key/provision.py USERNAME` in a private terminal. Save the password in a password manager and apply only the printed SQL in D1. Repeating this process replaces the only account and invalidates all its sessions. Disable any prior accounts when migrating.
3. Run `python share-key/build.py /tmp/site.zip`. Deploy the archive to the bound Pages project using Direct Upload with advanced mode. This archive contains only the worker and an inert fallback page. Verify the login screen, access denial before sign-in, both dashboard views and the report preview.
4. Confirm receipt checks and feed availability before relying on the display. Calendars outside verified years fail closed. The optional backup is documented under [opening backup](ops/opening-backup/README.md).

The owner data store uses the dedicated `owner-upstox/` prefix. An optional editorial edition is read from `market-impact.json`. An unavailable edition is reported as such. No alternate quote service is used.
