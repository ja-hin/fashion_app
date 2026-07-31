# Deploying AImageGen to a Hostinger VPS

This app is self-contained: FastAPI + uvicorn, with **SQLite + JSON files** under `data/`.
No separate database server is needed. Everything lives on one VPS.

Placeholders to replace as you go:
- `YOUR_VPS_IP`   — the server IP from Hostinger hPanel
- `yourdomain.com` — a domain you point at the VPS (needed for HTTPS)
- `deploy`        — the Linux user you'll run the app as

---

## 0. Before you start (do these once, locally)

- **Rotate your Gemini API key** at https://aistudio.google.com/ (the old one has been in this repo).
- Decide a strong **admin password**.
- Point a **domain** at the VPS if you want HTTPS (an A record → `YOUR_VPS_IP`).
  (You can start on the bare IP over HTTP, but log-in cookies are only fully safe over HTTPS.)

---

## 1. Create the VPS on Hostinger

1. hPanel → **VPS** → choose your plan.
2. **Operating System:** pick **Ubuntu 24.04 LTS** (plain OS, no panel needed).
3. Set a root password (or add your SSH key).
4. Note the **IP address**.

---

## 2. Connect + create a non-root user

```bash
ssh root@YOUR_VPS_IP

# create a user to run the app (safer than root)
adduser deploy
usermod -aG sudo deploy

# basic firewall: allow SSH + web only
apt update && apt install -y ufw
ufw allow OpenSSH
ufw allow 80
ufw allow 443
ufw --force enable
```

Log back in as that user:
```bash
ssh deploy@YOUR_VPS_IP
```

---

## 3. Install system packages

```bash
sudo apt update
sudo apt install -y python3-venv python3-pip nginx git
```

---

## 4. Get the app onto the server

Easiest is `scp` from your Mac (run this **on your Mac**, not the server):
```bash
# from the folder that CONTAINS vdofy_app
scp -r vdofy_app deploy@YOUR_VPS_IP:/home/deploy/vdofy_app
```
(Or use git if the project is in a repo.)

> Do **not** copy your local `data/` if you want a clean start — the server will create
> a fresh `data/` (new users.db, seeded admin) on first run. Copy `data/` only if you want
> to bring existing shoots/models/users over.

---

## 5. Python environment

```bash
cd /home/deploy/vdofy_app
python3 -m venv .venv
.venv/bin/pip install --upgrade pip
.venv/bin/pip install -r requirements.txt
```

---

## 6. Configure secrets via environment (recommended)

Create an env file that systemd will load (kept out of the code):
```bash
nano /home/deploy/vdofy_app/.env
```
Put in:
```
GEMINI_API_KEY=your_new_gemini_key
ADMIN_EMAIL=admin@yourdomain.com
ADMIN_PASSWORD=your_strong_admin_password
```
Save. Then lock it down:
```bash
chmod 600 /home/deploy/vdofy_app/.env
```

> Requires the small `config.py` change to read from env vars — ask Claude to do it
> ("env-var config"). Until then, edit `config.py` directly on the server instead.

---

## 7. Quick test run

```bash
cd /home/deploy/vdofy_app
set -a; source .env; set +a
.venv/bin/python main.py
```
You should see the startup banner. Ctrl+C to stop. (The "open browser" line is harmless on a server.)

---

## 8. Run it as a service (survives reboots/crashes)

```bash
sudo nano /etc/systemd/system/vdofy.service
```
```ini
[Unit]
Description=AImageGen (Vdofy)
After=network.target

[Service]
User=deploy
WorkingDirectory=/home/deploy/vdofy_app
EnvironmentFile=/home/deploy/vdofy_app/.env
ExecStart=/home/deploy/vdofy_app/.venv/bin/python main.py
Restart=always
RestartSec=3

[Install]
WantedBy=multi-user.target
```
```bash
sudo systemctl daemon-reload
sudo systemctl enable --now vdofy
sudo systemctl status vdofy      # should say active (running)
```
Logs: `journalctl -u vdofy -f`

The app now listens on **127.0.0.1:8080** internally (see note in step 10 about binding).

---

## 9. Nginx reverse proxy

```bash
sudo nano /etc/nginx/sites-available/vdofy
```
```nginx
server {
    listen 80;
    server_name yourdomain.com;

    client_max_body_size 25M;   # allow garment image uploads

    location / {
        proxy_pass         http://127.0.0.1:8080;
        proxy_set_header   Host $host;
        proxy_set_header   X-Real-IP $remote_addr;
        proxy_set_header   X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header   X-Forwarded-Proto $scheme;
        proxy_read_timeout 300;   # image generation can take a while
    }
}
```
```bash
sudo ln -s /etc/nginx/sites-available/vdofy /etc/nginx/sites-enabled/
sudo rm -f /etc/nginx/sites-enabled/default
sudo nginx -t && sudo systemctl reload nginx
```
Now `http://yourdomain.com` (or `http://YOUR_VPS_IP`) should load the app.

---

## 10. HTTPS (free SSL)

```bash
sudo apt install -y certbot python3-certbot-nginx
sudo certbot --nginx -d yourdomain.com
```
Follow the prompts. Certbot edits nginx to serve HTTPS and auto-renews.

> After HTTPS works, ask Claude for the "secure cookie" change so login cookies are
> only sent over TLS.

**Binding note:** the app currently binds `0.0.0.0:8080`. The `ufw` firewall (step 2)
already blocks port 8080 from the outside, so only nginx (localhost) can reach it —
that's fine. For extra safety you can change `host="0.0.0.0"` to `host="127.0.0.1"`
in `main.py` (ask Claude).

---

## 11. Back up your data

Everything is in `data/` (accounts, balances, shoots, images, logs). Back it up nightly:
```bash
crontab -e
```
```
0 3 * * * tar -czf /home/deploy/backup-$(date +\%F).tgz -C /home/deploy/vdofy_app data && find /home/deploy -name 'backup-*.tgz' -mtime +14 -delete
```
(For real safety, also copy those `.tgz` files off the server — e.g. to S3/Backblaze.)

---

## 12. Updating the app later

```bash
# copy new files up (scp/git), then:
sudo systemctl restart vdofy
```
Restart is required whenever `main.py` / `auth.py` / `models.py` change.
(Template-only changes take effect on browser reload, but restarting is always safe.)

---

## Must-do before public launch (security)

1. **Gate Recharge** — currently any signed-up user can add unlimited credits to themselves.
   Turn it into an admin-approved request or a real payment step.
2. **Env-var secrets** + rotated Gemini key (steps 6).
3. **Secure cookies** after HTTPS (step 10).
4. Keep `ADMIN_PASSWORD` strong and private; change the seeded admin email to yours.