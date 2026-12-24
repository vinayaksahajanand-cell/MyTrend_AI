# Runbook: HTTPS for the production API (prepared 2026-12-16, NOT executed)

Status: **prepared only. Nothing in this file has been run.** Every change below needs the owner's approval first (see "Approvals").

## Why
The live API answers only on `http://139.59.41.68`. Every `preview_url` is therefore `http://139.59.41.68/v1/templates/<id>/preview`, which an https web page, a release Android app and iOS block. Partner keys also travel in clear. All 37 live templates have their preview file (checked 2026-12-16); only the address scheme is the problem.

## What was read on the server (read-only, 2026-12-16)
- nginx 1.24.0; the API site is `/etc/nginx/sites-available/mytrend-ai` (`listen 80`, `server_name 139.59.41.68`, `/v1/` proxied to `127.0.0.1:8787`, `/` serves `frontend/dist`).
- Ports 80 and 443 are already open and used by ~30 other sites on the same server; `ufw` is inactive; `nginx -t` passes.
- certbot 2.9.0 with the `nginx` and `webroot` plugins, `certbot.timer` active, helper files `/etc/letsencrypt/options-ssl-nginx.conf` and `ssl-dhparams.pem` present, 29 certificates already issued (16 `nginx`, 13 `webroot`). `/var/www/html` exists and is used as the challenge folder below.
- `web/.env` has `PUBLIC_BASE_URL=http://139.59.41.68`.

## Inputs the owner must give
| Input | Value |
|---|---|
| `HOST`: the new API name, a subdomain of a domain the owner controls (for example `api.<your-domain>`) | **UNKNOWN** (owner chooses) |
| DNS: an `A` record `HOST -> 139.59.41.68`. If the DNS provider has a proxy ("orange cloud"), set it to DNS-only | owner does this; Claude cannot |

No new paid service is needed if the subdomain belongs to a domain the owner already has. Buying a new domain would be a separate expense decision.

## Approvals (one go for the whole scope)
1. **Nginx:** add ONE new site file `/etc/nginx/sites-available/mytrend-api-https` (+ symlink in `sites-enabled`) and `systemctl reload nginx` (graceful; never `restart`). The existing IP site `mytrend-ai` and every other site stay untouched.
2. **Certificate:** `certbot certonly --webroot` for `HOST` only (contacts Let's Encrypt; reuses the server's existing Let's Encrypt account; auto-renews through the existing `certbot.timer`).
3. **API setting:** change the single line `PUBLIC_BASE_URL=` in `/var/www/MyTrend_AI/web/.env` to `https://HOST` and restart ONLY `mytrend-api` (`pm2 restart mytrend-api`, no flags; same method as the 2026-12-16 segments change).
4. **Not included:** no change to other sites, firewall, DNS, worker, dispatcher, database, RunPod; no HSTS header; no redirect on the old IP address.

Expected effect: about 10 minutes; no downtime for other sites; `mytrend-api` is down for about 2 seconds at step 6.

## Steps (run in this order; stop at the first unexpected result)
Set once per SSH session: `HOST=<the chosen name>` and `B=/root/backups/pre-https-$(date +%Y%m%d-%H%M%S)`.

**0. Pre-checks (read-only)**
- From the PC: `nslookup $HOST` must answer `139.59.41.68`. If not, stop (DNS not ready; certbot would fail and nothing has changed yet).
- On the server: `nginx -t` OK, `pm2 ls` shows `mytrend-api` online.

**1. Backup**
```
mkdir -p $B && chmod 700 $B
cp -a /etc/nginx/sites-available/mytrend-ai $B/
cp -p /var/www/MyTrend_AI/web/.env $B/web.env.before
ls /etc/nginx/sites-enabled > $B/sites-enabled.txt
```

**2. HTTP-only site for HOST (needed to prove ownership to Let's Encrypt)**
```
cat > /etc/nginx/sites-available/mytrend-api-https <<EOF
server {
    listen 80;
    listen [::]:80;
    server_name $HOST;
    location /.well-known/acme-challenge/ { root /var/www/html; }
    location / { return 301 https://\$host\$request_uri; }
}
EOF
ln -s /etc/nginx/sites-available/mytrend-api-https /etc/nginx/sites-enabled/mytrend-api-https
nginx -t && systemctl reload nginx
```

**3. Certificate**
```
certbot certonly --webroot -w /var/www/html -d $HOST --non-interactive --agree-tos --deploy-hook "systemctl reload nginx"
```
Expected: "Successfully received certificate", files in `/etc/letsencrypt/live/$HOST/`. If certbot asks for an e-mail or account, stop and report; do not use the owner's e-mail without asking.

**4. HTTPS site (same proxy rules as the existing IP site)**
```
cat > /etc/nginx/sites-available/mytrend-api-https <<EOF
server {
    listen 80;
    listen [::]:80;
    server_name $HOST;
    location /.well-known/acme-challenge/ { root /var/www/html; }
    location / { return 301 https://\$host\$request_uri; }
}

server {
    listen 443 ssl http2;
    listen [::]:443 ssl http2;
    server_name $HOST;

    ssl_certificate     /etc/letsencrypt/live/$HOST/fullchain.pem;
    ssl_certificate_key /etc/letsencrypt/live/$HOST/privkey.pem;
    include /etc/letsencrypt/options-ssl-nginx.conf;
    ssl_dhparam /etc/letsencrypt/ssl-dhparams.pem;

    root /var/www/MyTrend_AI/frontend/dist;
    index index.html;

    location /v1/ {
        client_max_body_size 250m;
        proxy_read_timeout 300s;
        proxy_send_timeout 300s;

        proxy_pass http://127.0.0.1:8787;
        proxy_http_version 1.1;
        proxy_set_header Host \$host;
        proxy_set_header X-Real-IP \$remote_addr;
        proxy_set_header X-Forwarded-For \$proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto \$scheme;
    }

    location / {
        try_files \$uri \$uri/ /index.html;
    }
}
EOF
nginx -t && systemctl reload nginx
```

**5. Verify HTTPS before touching the API setting**
From the PC (replace `HOST`):
- `curl -s https://HOST/v1/health` -> `{"status":"ok"}`
- `curl -s -D - -o /dev/null -H "Range: bytes=0-99" https://HOST/v1/templates/action/preview` -> `206` and `video/mp4`
- `curl -s -o /dev/null -w "%{http_code}" https://HOST/v1/templates` -> `401` (no key)
- Unchanged: `curl -s http://139.59.41.68/v1/health` -> 200, and two other sites still answer (for example `curl -sI https://hirescop.com | head -1`).

**6. Switch the API's public address**
```
sed -i "s#^PUBLIC_BASE_URL=.*#PUBLIC_BASE_URL=https://$HOST#" /var/www/MyTrend_AI/web/.env
stat -c '%a %n' /var/www/MyTrend_AI/web/.env          # must still say 600
grep -c '^PUBLIC_BASE_URL=https://' /var/www/MyTrend_AI/web/.env    # 1
pm2 restart mytrend-api
```
Then (health 200 after about 2 s): `curl -s https://HOST/v1/health`, and with the owner's key `curl -s -H "Authorization: Bearer $MYTREND_KEY" https://HOST/v1/templates` -> every `preview_url` starts with `https://HOST/v1/templates/`. Play one in a browser on an https page.

**7. After success (separate, no approval needed for local docs)**
Replace `http://139.59.41.68` by `https://HOST` in `docs/API_HANDOFF/*`, the Postman collection and the partner/app configs. Tell partners the new base URL. The old IP address keeps working until the owner decides to retire it. Browser apps must also have their https origin in `API_CORS_ORIGINS` (not changed here; the file lists that key twice, a known item).

## Rollback (each step undoes on its own)
- Step 6: `cp -p $B/web.env.before /var/www/MyTrend_AI/web/.env && pm2 restart mytrend-api`
- Steps 2 to 4: `rm /etc/nginx/sites-enabled/mytrend-api-https && nginx -t && systemctl reload nginx` (the certificate may stay; to remove it: `certbot delete --cert-name $HOST`).
- Step 1 backups stay in `$B`. No other file is touched, so nothing else needs restoring.

## Risks and notes
- The server is shared; hence reload (not restart), `nginx -t` before every reload, a new file instead of editing existing ones, and `pm2 restart mytrend-api` only (never `restart all`).
- Let's Encrypt limits are not a concern for one certificate; a wrong DNS record only makes step 3 fail with no change made.
- HSTS is deliberately left out until https has run stably; it is hard to undo.
- Verified after the run: to be filled in by whoever executes it. Until then, treat every "expected" line above as unconfirmed.
