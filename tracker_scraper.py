import argparse
import ipaddress
import random
import socket
import struct
import time
import urllib.parse
import urllib.request
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta

import bencodepy
from sqlalchemy import bindparam, or_

from app import Item, app, db, utcnow
from torrent_parser import load_default_trackers

TIMEOUT = 5
BATCH = 70          # hashes per request
DB_BATCH = 700      # torrents per database commit
MAX_FAILURES = 3
PROTOCOL_ID = 0x41727101980


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


opener = urllib.request.build_opener(NoRedirect)


def public_address(host, port, kind):
    results = socket.getaddrinfo(host, port, type=kind)
    if not all(ipaddress.ip_address(r[4][0]).is_global for r in results):
        raise OSError("Tracker does not resolve to a public address")
    return results[0]


class UdpTracker:
    def __init__(self, url):
        parts = urllib.parse.urlsplit(url)
        family, kind, proto, _, address = public_address(
            parts.hostname, parts.port, socket.SOCK_DGRAM)
        self.sock = socket.socket(family, kind, proto)
        self.sock.connect(address)
        self.connection_id = 0
        self.expires = 0

    def close(self):
        self.sock.close()

    def _exchange(self, connection_id, action, payload=b""):
        transaction = random.getrandbits(32)
        self.sock.send(struct.pack("!QII", connection_id, action, transaction) + payload)
        deadline = time.monotonic() + TIMEOUT
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError
            self.sock.settimeout(remaining)
            reply = self.sock.recv(4096)
            if len(reply) >= 8 and struct.unpack_from("!I", reply, 4)[0] == transaction:
                break
        if struct.unpack_from("!I", reply)[0] != action:
            raise ValueError("Tracker returned an error")
        return reply[8:]

    def scrape(self, hashes):
        if time.monotonic() >= self.expires:
            reply = self._exchange(PROTOCOL_ID, 0)
            self.connection_id = struct.unpack("!Q", reply[:8])[0]
            self.expires = time.monotonic() + 55

        body = self._exchange(self.connection_id, 2, b"".join(hashes))
        records = struct.iter_unpack("!III", body[:len(body) // 12 * 12])
        return {info_hash: (seeders, leechers)
                for info_hash, (seeders, _, leechers) in zip(hashes, records)}


def scrape_http(url, hashes):
    parts = urllib.parse.urlsplit(url)
    head, _, last = parts.path.rpartition("/")
    if not last.startswith("announce"):
        raise ValueError("Tracker does not support scraping")
    public_address(parts.hostname, parts.port or (443 if parts.scheme == "https" else 80),
                   socket.SOCK_STREAM)

    path = f"{head}/{last.replace('announce', 'scrape', 1)}"
    query = "&".join(f"info_hash={urllib.parse.quote(h, safe='')}" for h in hashes)
    if parts.query:
        query = f"{parts.query}&{query}"
    target = urllib.parse.urlunsplit((parts.scheme, parts.netloc, path, query, ""))

    request = urllib.request.Request(target, headers={"User-Agent": "NyaaClone-Scraper"})
    with opener.open(request, timeout=TIMEOUT) as response:
        files = bencodepy.decode(response.read(1024 * 1024))[b"files"]

    return {h: (files[h].get(b"complete", 0), files[h].get(b"incomplete", 0))
            for h in hashes if h in files}


def scrape_tracker(url, hashes, failures):
    counts = {}
    udp = None
    try:
        for start in range(0, len(hashes), BATCH):
            if failures[url] >= MAX_FAILURES:
                break
            batch = hashes[start:start + BATCH]
            try:
                if url.lower().startswith("udp://"):
                    udp = udp or UdpTracker(url)
                    counts.update(udp.scrape(batch))
                else:
                    counts.update(scrape_http(url, batch))
                failures[url] = 0
            except Exception as exc:
                failures[url] += 1
                host = urllib.parse.urlsplit(url).netloc
                print(f"Failed {host}: {type(exc).__name__}")
    finally:
        if udp:
            udp.close()
    return counts


def tracker_jobs(rows, defaults):
    jobs = {}
    for _, info_hash, magnet in rows:
        query = urllib.parse.parse_qs(urllib.parse.urlsplit(magnet).query)
        trackers = set(query.get("tr", []))
        if not trackers or trackers & set(defaults):
            trackers |= set(defaults)
        for url in trackers:
            if url.lower().startswith(("udp://", "http://", "https://")):
                jobs.setdefault(url, []).append(bytes.fromhex(info_hash))
    return jobs


def best_counts(results):
    best = {}
    for counts in results:
        for info_hash, (seeders, leechers) in counts.items():
            if isinstance(seeders, int) and isinstance(leechers, int):
                old = best.get(info_hash, (0, 0))
                best[info_hash] = (max(old[0], min(seeders, 10**7)),
                                   max(old[1], min(leechers, 10**7)))
    return best


def save(rows, best):
    items = Item.__table__
    statement = items.update().where(items.c.id == bindparam("row_id"))
    fresh, unanswered = [], []
    for row_id, info_hash, _ in rows:
        values = {"row_id": row_id, "last_scraped": utcnow()}
        counts = best.get(bytes.fromhex(info_hash))
        if counts:
            fresh.append({**values, "seeders": counts[0], "leechers": counts[1]})
        else:
            unanswered.append(values)

    for batch in (fresh, unanswered):
        if batch:
            db.session.execute(statement, batch)
    db.session.commit()
    return len(fresh)


def main():
    parser = argparse.ArgumentParser(description="Update seeder and leecher counts.")
    parser.add_argument("--limit", type=int, default=5000, help="torrents per run")
    parser.add_argument("--max-age", type=int, default=30,
                        help="skip torrents scraped in the last N minutes")
    args = parser.parse_args()

    with app.app_context():
        cutoff = utcnow() - timedelta(minutes=args.max_age)
        rows = (db.session.query(Item.id, Item.info_hash, Item.magnet)
                .filter(or_(Item.last_scraped.is_(None), Item.last_scraped <= cutoff))
                .order_by(Item.last_scraped.asc().nulls_first()) 
                .limit(args.limit).all())
        db.session.remove()

        defaults = load_default_trackers()
        failures = Counter()
        updated = 0
        with ThreadPoolExecutor(max_workers=10) as pool:
            for start in range(0, len(rows), DB_BATCH):
                chunk = rows[start:start + DB_BATCH]
                jobs = tracker_jobs(chunk, defaults)
                results = pool.map(
                    lambda job: scrape_tracker(*job, failures), jobs.items())
                updated += save(chunk, best_counts(results))
        print(f"Updated {updated} of {len(rows)} stale torrents.")


if __name__ == "__main__":
    main()