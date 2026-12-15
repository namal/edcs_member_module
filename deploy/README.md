# AWS Ubuntu deployment

Deployed on 11 December 2026 to `ubuntu@13.203.200.64`.

- Member portal: <https://balance-sheet.edcs.lk/>
- Existing complaint site: <https://complaint.edcs.lk/>
- Application directory: `/srv/member-module`
- Python environment: `/srv/member-module/.venv` (Python 3.14)
- Settings module: `config.settings_production`
- Service: `member-module.service`, enabled at boot and restarted on failure
- Gunicorn: `127.0.0.1:8001`, proxied by Nginx
- Database: local PostgreSQL `admindb`, with SSL required
- Private settings: `/srv/member-module/.env`, mode `0600`

The SSH PEM key stays on the local machine and is excluded from uploads and Git.
Existing application users and passwords are retained. The server has its own
random Django secret. Cookies use member-specific names, the `/` path and no
Domain attribute, so they belong only to `balance-sheet.edcs.lk`.

The member portal has its own Nginx server block in
`/etc/nginx/conf.d/member-system.conf`, using `server_name balance-sheet.edcs.lk`.
Its source is `deploy/nginx-member-system.conf`. The previous member-system
include was removed from `/etc/nginx/conf.d/edcs.conf`, and the obsolete snippet
was removed. The complaint application has its original independent routes; its
former `/member-system/` path is no longer handled by Django. Configuration and
private-environment backups are under `/var/backups/member-module/`.

## Operations

### Member ledger reports release on 13 December 2026

Deployed **Reports → Member ledger sheets**, the member account sheets and loan
statements, their navigation links and updated styles (`edcs-27`). The release
contains 442 runtime files. Database migration `0058` was already applied; no
further migrations were needed.

The feature passed 90 relevant regression tests and desktop/mobile Chrome checks
before packaging. Staging checks on a disposable production database copy verified
the member sheet, 11 account transaction statements, the loan statement and CSV
export. Live report checks then passed in a read-only database transaction.

Fresh backups and the deployed-file manifest are retained in
`/var/backups/member-module/member-ledger-release-q29_yqb9/`:

- `app-before.tar.gz`: application and collected assets before this update, plus
  private server settings.
- `database.dump`: custom-format database backup taken while the member app was
  stopped, immediately before deployment.
- `rehearsal.dump`: database snapshot used for staging checks.
- `release-manifest.json`: SHA-256 checksums of all deployed runtime files.

All 77 existing member-table row counts and existing user credentials were
unchanged. The member service restarted successfully, the report route requires
login, and the complaint homepage response hash was unchanged. Cloudflare still
challenges automated public HTTPS checks; origin checks passed. The jobs timer
remains inactive.

### Release on 13 December 2026

Deployed the current local application, including the December banner, Sri Lanka
clock and snowfall, account transfers, shared lager access and loan account
availability. The transfer edit view and service now distinguish an omitted ID
from ID `0`, so an invalid edit cannot fall back to add permission.

Applied migrations `0054` through `0058` and collected the updated static assets.
Before deployment, the migrations were rehearsed on a disposable copy of the live
database. The 70 permission and account-transfer tests passed after the permission
fix. Currency, contribution-balance and session JavaScript checks also passed.

Backups and the deployed-file manifest are retained on AWS in
`/var/backups/member-module/release-y_j1z19e/`:

- `app-before.tar.gz`: previous application, collected assets and private settings.
- `database.dump`: PostgreSQL custom-format backup taken with the app stopped,
  immediately before the live update.
- `rehearsal.dump`: database snapshot used for the migration rehearsal.
- `release-manifest.json`: SHA-256 checksums of the 436 deployed runtime files.

Deployment checks confirmed unchanged row counts in all 72 existing member tables
and unchanged usernames and password hashes. The login page served successfully
from Gunicorn, Nginx configuration validation passed, and the complaint homepage
response hash was unchanged. The member jobs timer remains inactive. Cloudflare
continues to challenge automated public HTTPS requests; application health was
checked directly at the origin.

Connect from the project root:

```bash
ssh -i CMS-Namal.pem ubuntu@13.203.200.64
```

On the server:

```bash
sudo systemctl status member-module
sudo journalctl -u member-module -n 100 --no-pager
sudo systemctl restart member-module
cd /srv/member-module
DJANGO_SETTINGS_MODULE=config.settings_production .venv/bin/python manage.py check
DJANGO_SETTINGS_MODULE=config.settings_production .venv/bin/python manage.py migrate --noinput
DJANGO_SETTINGS_MODULE=config.settings_production .venv/bin/python manage.py collectstatic --noinput
```

Preserve the server's `.env` when uploading later releases; exclude local virtual
environments, `.git`, private keys, local credentials and backups. Build the CSS
with `npm run build:css` before uploading changed templates. Install dependencies
from `requirements-production.txt`, apply migrations, collect static files and
restart the service after uploading. Back up the database before schema changes.

## HTTPS

The domain resolves through Cloudflare. Browser HTTPS terminates at Cloudflare,
which connects to the existing Nginx HTTP listener. The member virtual host
redirects HTTP visitors to `https://balance-sheet.edcs.lk/` and forwards the
visitor's HTTPS scheme to Django. Its proxy-scheme map is in
`/etc/nginx/conf.d/member-proxy.conf`; forwarded scheme headers are trusted only
when the direct peer belongs to `/etc/nginx/member-cloudflare-networks.conf`.
Other clients cannot bypass the redirect by supplying their own forwarding
header. The complaint application's own routing and proxy headers are unchanged.

The corresponding configuration sources are in `deploy/`. Cloudflare publishes
its trusted networks at [IPv4 ranges](https://www.cloudflare.com/ips-v4/) and
[IPv6 ranges](https://www.cloudflare.com/ips-v6/).

The server's private `.env` uses:

```dotenv
DJANGO_ALLOWED_HOSTS=balance-sheet.edcs.lk,127.0.0.1,localhost
DJANGO_CSRF_TRUSTED_ORIGINS=https://balance-sheet.edcs.lk
DJANGO_SCRIPT_NAME=
DJANGO_COOKIE_SECURE=true
DJANGO_SSL_REDIRECT=true
```

The application uses `/login/`, `/admin/` and `/static/` directly at the root.
Both session and CSRF cookies are secure and host-only. Gunicorn continues to
listen only on loopback. Existing database records and user passwords are
preserved; users sign in again on the new hostname.

## Scheduled processing

`member-module-jobs.service` and `member-module-jobs.timer` are prepared but are
not activated. They would run completed-interest posting and due membership-status
changes hourly at minute 15. Automatic approval review required explicit approval
for these ongoing database changes. Website deployment does not depend on the
timer being enabled.

## Verification

The original deployment verified PostgreSQL SSL, migrations and PDF rendering.
For the subdomain move, checked HTTPS redirects, rejection of spoofed proxy
headers, root login links, secure host-only cookie paths, authenticated dashboard
and administration pages, idle-session polling and an HTTPS-origin CSRF-protected
session heartbeat. Temporary test sessions were deleted. Three regression tests
cover session behavior at the root and under a path prefix.

The complaint homepage, branch API and department API returned identical response
hashes before and after the change. Its old `/member-system/` URL now returns the
complaint application's frontend, rather than serving the member portal.

Cloudflare challenges automated requests to the public domain, which prevents a
full automated check through its browser protection. Origin routing and
application behavior were checked separately without changing those rules.
