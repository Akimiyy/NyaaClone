# NyaaClone

A lightweight, self-hosted torrent index inspired by NyaaV2, built with **Python**, **Flask**, and **SQLite**. Designed to run identically on **Windows 10** and **Linux**, with storage and database optimizations tailored for both **SSDs** and **mechanical HDDs**.

## Features

- **Zero-Dependency Database & Full-Text Search:** Uses SQLite in `WAL` mode with memory caching and **SQLite FTS5** inverted indexing for sub-millisecond multi-term, phrase, and exclusion (`-term`) queries without external services like Elasticsearch.
- **HDD & SSD Friendly Storage:** Stores `.torrent` files using 2-level directory sharding (`uploads/ab/cd/<info_hash>.torrent`) with atomic file replacement (`.tmp` -> `.torrent`) and automatic empty directory cleanup.
- **qBittorrent & `*arr` Ready:**
  - Nyaa-compatible XML RSS feed (`/?page=rss`) with `xmlns:nyaa` metadata tags (`seeders`, `leechers`, `downloads`, `infoHash`, `category`, `size`).
  - Automatic `info_hash` calculation, file tree extraction, and public tracker injection (`trackers.txt`) into both `.torrent` files and `magnet:` URIs.
- **Multi-Hash Tracker Scraper:** Standalone `tracker_scraper.py` supporting concurrent **BEP-15 UDP** (up to 70 hashes per packet) and **HTTP/HTTPS** batch scraping to keep peer stats updated.
- **Moderation & Accounts:**
  - Supports both **Anonymous** uploads and registered accounts.
  - Row status highlights (**Trusted**, **Remake**, **Batch**).
  - Built-in `/mod` dashboard, user reporting, account bans, and CLI moderator promotion (`flask promote-mod <username>`).
- **Security Hardened:** Global `Flask-WTF` CSRF protection, strict SHA-1 hex path validation against directory traversal, Bencode depth/header checks, duplicate `info_hash` prevention, and comment rate-limiting.
- **UI/UX:** Clean Dark Gray theme (`#16171a`) with subtle, toggleable falling sakura petals, responsive mobile/desktop layout, and instant client-side table filtering.

## Project Structure

```text
nyaaclone/
├── app.py                  # Main Flask application, routes, FTS5 search & RSS feed
├── torrent_parser.py       # Bencode decoder, SHA-1 hash & magnet URI generator
├── uploads_manager.py      # Sharded atomic file storage & download handler
├── tracker_scraper.py      # Multi-hash UDP (BEP-15) & HTTP tracker scraper
├── gunicorn.conf.py        # Production WSGI config for Linux
├── trackers.txt            # Default public trackers merged on upload
├── requirements.txt        # Python dependencies
├── templates/              # Jinja2 templates (base, index, view, upload, auth, mod, error)
└── static/                 # Dark gray theme CSS, sakura canvas & vanilla JS
```

## Quick Start

### 1. Clone & Install Dependencies

```bash
git clone https://github.com/Akimiyy/NyaaClone.git
cd nyaaclone
```

**Windows 10 (PowerShell / CMD):**
```powershell
python -m venv venv
venv\Scripts\activate
pip install -r requirements.txt
```

**Linux:**
```bash
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt
```

### 2. Run the Application

**Development (Windows 10 / Linux):**
```bash
python app.py
```
Open `http://127.0.0.1:5000` in your browser. The SQLite database (`nyaaclone.db`) and `uploads/` directory are initialized automatically on first run.

**Production (Linux with Gunicorn):**
```bash
gunicorn app:app
```
Gunicorn automatically loads `gunicorn.conf.py` (binds to `0.0.0.0:8000` with `2 * CPU + 1` workers).

## Administration & Scraping

### Promote a Moderator
Register an account through the web UI, then grant moderator privileges via CLI:
```bash
flask promote-mod <username>
```
Moderators can access `/mod` to review user reports, update torrent statuses (`Trusted`, `Remake`, `Batch`), delete entries, or ban accounts.

### Update Seeders / Leechers
Run the scraper manually or schedule it to run every 15 minutes (safe to run alongside the live server thanks to SQLite WAL mode):

```bash
python tracker_scraper.py
```

**Linux Cron Example (`crontab -e`):**
```cron
*/15 * * * * /path/to/nyaaclone/venv/bin/python /path/to/nyaaclone/tracker_scraper.py
```

## License

MIT License

# Preview

[Link to Preview](https://github.com/Akimiyy/NyaaClone/blob/master/preview/1.png)
