# NyaaClone

A self-hosted torrent index written in **Python 3** and **Flask**, inspired by NyaaV2 (`nyaadevs/nyaa`). Unlike the upstream NyaaV2 codebase (which targets legacy Python 3.7, MariaDB, and Elasticsearch), this implementation uses modern Python dependencies and **SQLite (WAL + FTS5)** so it can be deployed on a single Linux VPS or tested locally on Windows 10 with minimal resource overhead.

## Architecture & Trade-offs

- **Database & Search:** Uses SQLite in `WAL` mode with memory caching and **SQLite FTS5** inverted indexing for boolean/phrase search (`AND`, `OR`, `-exclude`, `"exact"`). This requires zero external database services and scales comfortably up to ~300,000–500,000 torrents. *(If your instance scales beyond that or needs high write concurrency, see [MIGRATE.md](MIGRATE.md) for the PostgreSQL migration guide.)*
- **File Storage:** Stores `.torrent` files in a 2-level sharded directory structure (`uploads/<hash[:2]>/<hash[2:4]>/<info_hash>.torrent`) using atomic `.tmp` replacement to prevent file corruption and avoid directory slowdowns on both SSDs and mechanical HDDs.
- **BitTorrent & qBittorrent Compatibility:**
  - Nyaa-compatible XML RSS feed (`/?page=rss`) implementing the `xmlns:nyaa` namespace (`seeders`, `leechers`, `downloads`, `infoHash`, `category`, `size`, `trusted`, `remake`).
  - Automatic `info_hash` SHA-1 calculation, file list parsing (`bencode.py`), and public tracker injection (`trackers.txt`) into both `.torrent` files and `magnet:` URIs.
- **Multi-Hash Tracker Scraper:** Standalone `tracker_scraper.py` implementing concurrent **BEP-15 UDP** (up to 70 hashes per packet) and **HTTP/HTTPS** batch scraping.
- **Moderation & Accounts:** Global `Flask-WTF` CSRF protection, strict SHA-1 hex path validation, Bencode depth/header checks, duplicate `info_hash` prevention, anonymous or account-based uploads, row highlights (**Trusted**, **Remake**, **Batch**), timezone selector, and a `/mod` dashboard.

---

## Project Structure

```text
NyaaClone/
├── app.py                  # Flask application, routes, RSS feed & moderation panel
├── database.py             # SQLAlchemy models, SQLite WAL pragmas & FTS5 setup
├── timezones.py            # Timezone conversion helpers for timestamps
├── torrent_parser.py       # Bencode decoder, SHA-1 hash & magnet URI builder
├── uploads_manager.py      # Sharded atomic storage & torrent download handler
├── tracker_scraper.py      # Concurrent UDP (BEP-15) & HTTP multi-hash scraper
├── gunicorn.conf.py        # Gunicorn WSGI production settings
├── trackers.txt            # Default public trackers merged on upload
├── requirements.txt        # Python dependencies
├── MIGRATE.md              # Step-by-step SQLite -> PostgreSQL migration guide
├── templates/              # Jinja2 templates (base, index, view, upload, auth, mod, error)
└── static/                 # Dark gray CSS theme, sakura canvas & vanilla JS
```

---

## Local Development (Windows 10 / Linux)

```bash
git clone https://github.com/Akimiyy/NyaaClone.git
cd NyaaClone

# Windows 10
python -m venv venv
venv\Scripts\activate

# Linux
python3 -m venv venv
source venv/bin/activate

pip install -r requirements.txt
python app.py
```
Access the development server at `http://127.0.0.1:5000`. The SQLite database (`nyaaclone.db`) and `uploads/` directory are created automatically on startup.

---

## Production Deployment (Linux VPS — Ubuntu / Debian)

### 1. System Packages & Directory Setup
```bash
sudo apt update && sudo apt install -y python3-venv python3-pip nginx sqlite3 certbot python3-certbot-nginx
sudo mkdir -p /var/www/nyaaclone /var/backups/nyaaclone
sudo chown -R USER:USER /var/www/nyaaclone
```

Clone the repository into `/var/www/nyaaclone` and install dependencies:
```bash
git clone https://github.com /var/www/nyaaclone
cd /var/www/nyaaclone
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt
```

### 2. Security Configuration (Mandatory Before Going Live)
1. **Generate a strong `SECRET_KEY`:**
   ```bash
   python3 -c "import secrets; print(secrets.token_hex(32))"
   ```
2. **Bind Gunicorn to localhost only:** In `gunicorn.conf.py`, set `bind = "127.0.0.1:8000"` so Gunicorn is only accessible behind Nginx.
3. **Set file ownership to `www-data`:**
   ```bash
   sudo chown -R www-data:www-data /var/www/nyaaclone /var/backups/nyaaclone
   ```

### 3. Systemd Service (`/etc/systemd/system/nyaaclone.service`)
Create the service unit file (replace `<YOUR_GENERATED_SECRET_KEY>` with the output from step 2):

```ini
[Unit]
Description=NyaaClone Gunicorn WSGI Service
After=network.target

[Service]
User=www-data
Group=www-data
WorkingDirectory=/var/www/nyaaclone
Environment="PATH=/var/www/nyaaclone/venv/bin"
Environment="SECRET_KEY=<YOUR_GENERATED_SECRET_KEY>"
ExecStart=/var/www/nyaaclone/venv/bin/gunicorn --config gunicorn.conf.py app:app
Restart=always
RestartSec=3

[Install]
WantedBy=multi-user.target
```

Enable and start the service:
```bash
sudo systemctl daemon-reload
sudo systemctl enable --now nyaaclone
sudo systemctl status nyaaclone
```

### 4. Nginx Reverse Proxy (`/etc/nginx/sites-available/nyaaclone`)

```nginx
limit_req_zone \$binary_remote_addr zone=nyaa_write:10m rate=6r/m;

server {
    listen 80;
    server_name yourdomain.com https://yourdomain.com;

    client_max_body_size 2M;

    location /static/ {
        alias /var/www/nyaaclone/static/;
        expires 7d;
        add_header Cache-Control "public, no-transform";
    }

    location ~ ^/(upload|auth) {
        limit_req zone=nyaa_write burst=3 nodelay;
        proxy_pass http://127.0.0.1:8000;
        proxy_set_header Host \$host;
        proxy_set_header X-Real-IP \$remote_addr;
        proxy_set_header X-Forwarded-For \$proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto \$scheme;
    }

    location / {
        proxy_pass http://127.0.0.1:8000;
        proxy_set_header Host \$host;
        proxy_set_header X-Real-IP \$remote_addr;
        proxy_set_header X-Forwarded-For \$proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto \$scheme;
        proxy_read_timeout 30s;
    }
}
```

Enable the site and issue an SSL certificate:
```bash
sudo ln -s /etc/nginx/sites-available/nyaaclone /etc/nginx/sites-enabled/
sudo nginx -t && sudo systemctl reload nginx
sudo certbot --nginx -d yourdomain.com -d https://yourdomain.com
```

---

## Operations & Maintenance

### Granting Moderator Access
Create a regular account via the web interface, then promote it from the server shell:
```bash
cd /var/www/nyaaclone
sudo -u www-data venv/bin/flask promote-mod <username>
```

### Automated Tracker Scraping & Live SQLite Backups
Open the `www-data` crontab (`sudo crontab -u www-data -e`) and add:
```cron
# Refresh seeders/leechers every 15 minutes
*/15 * * * * /var/www/nyaaclone/venv/bin/python /var/www/nyaaclone/tracker_scraper.py >/dev/null 2>&1

# Safe online SQLite WAL backup daily at 04:00 AM
0 4 * * * sqlite3 /var/www/nyaaclone/nyaaclone.db ".backup '/var/backups/nyaaclone/nyaaclone_\$(date +\%F).db'"
```

## Scaling & Migration

Running on SQLite requires zero extra infrastructure, but if you outgrow single-file concurrency, follow the step-by-step instructions in [MIGRATE.md](MIGRATE.md) to switch to **PostgreSQL**.

## License

MIT License
