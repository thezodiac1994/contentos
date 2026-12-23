# ContentOS — Single-Server Ubuntu Deployment Guide

Exact steps to bring ContentOS up for the first time on one Ubuntu 24.04 LTS server using Docker Compose and Caddy HTTPS.

> **Verification status:** Steps marked **[NOT YET RUN]** have not been executed on a real Ubuntu server yet because Docker, public DNS/TLS, and live API keys are unavailable in the development pod. The database migrations, passkey auth flows, object storage interface, and `infra/backup.sh` / `infra/restore.sh` were tested locally against PostgreSQL 16.

---

## 1. Server prerequisites **[NOT YET RUN]**

Provision one Ubuntu 24.04 server (recommended: 4+ vCPU, 8+ GB RAM, 80+ GB SSD for video renders and PostgreSQL) and point an `A` / `AAAA` DNS record for your domain (e.g. `factory.example.com`) at the server's public IP.

Open ports `80/tcp` and `443/tcp` (and `22/tcp` for SSH), then install Docker Engine and the Compose plugin:

```bash
sudo apt-get update
sudo apt-get install -y ca-certificates curl git
curl -fsSL https://get.docker.com | sudo sh
sudo usermod -aG docker "$USER"
# Log out and back in so the docker group takes effect.
docker --version && docker compose version
```

---

## 2. Clone and configure secrets **[NOT YET RUN]**

```bash
git clone <your-repo-url> /opt/contentos
cd /opt/contentos
cp .env.example .env
chmod 600 .env
```

Generate strong random values for the required local secrets:

```bash
python3 -c "import secrets; print('POSTGRES_PASSWORD=' + secrets.token_urlsafe(24))"
python3 -c "import secrets; print('CONTENTOS_SIGNING_SECRET=' + secrets.token_hex(32))"
python3 -c "import secrets; print('CONTENTOS_CLI_TOKEN=' + secrets.token_urlsafe(32))"
python3 -c "import secrets; print('LABEL_TOKEN=' + secrets.token_urlsafe(24))"
```

Fill in `.env`:

| Variable | Required | Notes |
| --- | --- | --- |
| `POSTGRES_PASSWORD` | Yes | Random password for PostgreSQL `contentos` role |
| `CONTENTOS_DOMAIN` | Yes | Public hostname (e.g. `factory.example.com`) for Caddy TLS |
| `CONTENTOS_ACME_EMAIL` | Yes | Email for Let's Encrypt certificate expiry notices |
| `CONTENTOS_RP_ID` | Yes | Must match `CONTENTOS_DOMAIN` (e.g. `factory.example.com`) |
| `CONTENTOS_RP_ORIGIN` | Yes | Exact HTTPS origin (e.g. `https://factory.example.com`) |
| `CONTENTOS_SIGNING_SECRET` | Yes | 64-char hex secret for short-lived signed media links & channel confirmation |
| `CONTENTOS_CLI_TOKEN` | Yes (for CLI) | Bearer token for `curl`/CLI only; never used in browser |
| `LABEL_TOKEN` | Yes | Guards the `/label` gold-set labelling UI only |
| `CONTENTOS_TRUSTED_PROXIES` | Default ok | Compose defaults to Docker private CIDRs + loopback so Caddy's `X-Real-Client-IP` is trusted while forged client headers are ignored |
| `CONTENTOS_S3_ENDPOINT`, `CONTENTOS_S3_BUCKET`, `CONTENTOS_S3_ACCESS_KEY_ID`, `CONTENTOS_S3_SECRET_ACCESS_KEY` | Optional | Set for Cloudflare R2; leave blank for local disk (`/data/objects`) |
| `TELEGRAM_BOT_TOKEN`, `TELEGRAM_WEBHOOK_SECRET`, `TELEGRAM_ALLOWED_CHAT_IDS` | Optional | Enables Telegram breaker alerts & slash commands |
| `LLM_BASE_URL`, `LLM_API_KEY`, `ELEVENLABS_API_KEY`, `CONTENTOS_YT_CLIENT_SECRETS` | For live runs | Model provider, ElevenLabs TTS, and YouTube OAuth client JSON |

---

## 3. Build and start the stack **[NOT YET RUN]**

```bash
cd /opt/contentos
docker compose -f infra/compose.yaml up -d --build
docker compose -f infra/compose.yaml ps
```

Wait for `db`, `migrate` (exits `0`), `api`, `worker`, `web`, and `caddy` to report healthy, then verify HTTPS and the unauthenticated guard:

```bash
curl -fsS "https://${CONTENTOS_DOMAIN}/healthz"
# Expect: {"ok":true}

curl -i "https://${CONTENTOS_DOMAIN}/api/v1/home"
# Expect: HTTP/2 401 {"detail":"Passkey sign-in required"}
```

---

## 4. First passkey registration **[NOT YET RUN on live TLS]**

1. Mint a 15-minute one-time bootstrap code on the server:
   ```bash
   docker compose -f infra/compose.yaml exec api \
     python -m contentos.auth bootstrap --name "Your Name"
   ```
2. Open `https://<your-domain>/signin` on your phone.
3. Enter the one-time code and a device label (e.g. `iPhone`), then tap **Register passkey** and approve with Face ID / Touch ID.
4. Once signed in, use **Add a second device** to pair your laptop, and **Invite second person** (hard-capped at 2 users) to onboard your co-owner.
5. Open `https://<your-domain>/intake` to add your first channel (confirming the structural sheet), add a topic with at least 5 primary sources + excerpts, resume the channel from the **Channels** card, and queue a video.

---

## 5. Backup and restore drill

> **Status:** Tested locally against PostgreSQL 16 + local object directory via `DATABASE_URL`; the Docker Compose `exec -T db` branch is **[NOT YET RUN]**.

Take a verified backup (PostgreSQL custom dump + local objects tarball + `SHA256SUMS`):

```bash
cd /opt/contentos
./infra/backup.sh /var/backups/contentos
ls -la /var/backups/contentos/
```

Run a restore drill into a scratch database (safe to run without touching production) or during a maintenance window:

```bash
# 1. Verify restore refuses without --confirm (expect exit code 2):
./infra/restore.sh /var/backups/contentos/contentos-<STAMP>

# 2. Full restore (stops api/worker first so no writes race the restore):
docker compose -f infra/compose.yaml stop api worker
./infra/restore.sh /var/backups/contentos/contentos-<STAMP> --confirm
docker compose -f infra/compose.yaml start api worker
```

Schedule nightly backups via `cron` or a systemd timer and copy `/var/backups/contentos` off-box (e.g. to a separate R2 bucket or encrypted object store).
