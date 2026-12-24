import hashlib
from pathlib import Path
from urllib.parse import quote

import bencodepy

MAX_DEPTH = 10
MAX_OWN_TRACKERS = 5
TRACKER_SCHEMES = ("http://", "https://", "udp://", "ws://", "wss://")
TRACKERS_FILE = Path(__file__).resolve().with_name("trackers.txt")


class TorrentError(ValueError):
    pass


def human_size(size):
    if size < 1024:
        return f"{size} B"
    for unit in ("KiB", "MiB", "GiB", "TiB"):
        size /= 1024
        if size < 1024 or unit == "TiB":
            return f"{size:.1f} {unit}"


def _tracker_url(raw):
    if not isinstance(raw, bytes) or len(raw) > 512:
        return None
    url = raw.decode("utf-8", errors="replace").strip()
    return url if url.lower().startswith(TRACKER_SCHEMES) else None


def load_default_trackers():
    try:
        lines = TRACKERS_FILE.read_text(encoding="utf-8-sig").splitlines()
    except FileNotFoundError:
        return []
    urls = (_tracker_url(line.encode()) for line in lines)
    return list(dict.fromkeys(url for url in urls if url))


def _skip(data, pos, depth):
    """Return the offset just past the bencoded value at pos."""
    if pos >= len(data):
        raise TorrentError("The torrent file is truncated.")
    token = data[pos:pos + 1]
    if token == b"i":
        return data.index(b"e", pos + 1) + 1
    if token in (b"l", b"d"):
        if depth >= MAX_DEPTH:
            raise TorrentError("The torrent file is nested too deeply.")
        pos += 1
        while data[pos:pos + 1] != b"e":
            pos = _skip(data, pos, depth + 1)
        return pos + 1
    colon = data.index(b":", pos)
    length = data[pos:colon]
    if not length.isdigit():
        raise TorrentError("That is not a valid torrent file.")
    end = colon + 1 + int(length)
    if end > len(data):
        raise TorrentError("The torrent file is truncated.")
    return end


def _raw_entries(data):
    """Check nesting depth and map each top-level key to its untouched bytes."""
    pos, entries = 1, {}
    while data[pos:pos + 1] != b"e":
        key_end = _skip(data, pos, 1)
        value_end = _skip(data, key_end, 1)
        key = data[pos:key_end].partition(b":")[2]
        if key in entries:
            raise TorrentError("The torrent contains duplicate keys.")
        entries[key] = data[key_end:value_end]
        pos = value_end
    if pos != len(data) - 1 or b"info" not in entries:
        raise TorrentError("That is not a valid torrent file.")
    return entries


def _text(value):
    if not isinstance(value, bytes):
        raise TorrentError("The torrent contains an invalid text field.")
    return value.decode("utf-8", errors="replace")


def _length(value):
    if not isinstance(value, int) or not 0 <= value < 2**62:
        raise TorrentError("The torrent contains an invalid file size.")
    return value


def _file_list(info, name):
    if b"files" not in info:
        return [(name, _length(info.get(b"length")))]

    files = []
    for entry in info[b"files"]:
        if b"p" in entry.get(b"attr", b""):
            continue
        parts = entry.get(b"path.utf-8") or entry.get(b"path")
        if not isinstance(parts, list) or not parts:
            raise TorrentError("The torrent contains an invalid file path.")
        files.append(("/".join(_text(p) for p in parts), _length(entry.get(b"length"))))
    return files


def _tracker_tiers(meta):
    tiers = []
    announce_list = meta.get(b"announce-list")
    if isinstance(announce_list, list):
        for tier in announce_list:
            if isinstance(tier, list):
                urls = [url for url in map(_tracker_url, tier) if url]
                if urls:
                    tiers.append(urls)

    announce = _tracker_url(meta.get(b"announce"))
    if announce and not any(announce in tier for tier in tiers):
        tiers.insert(0, [announce])
    return tiers


def _add_trackers(entries, tiers, extra):
    codec = bencodepy.Bencode()
    all_tiers = tiers + [[url] for url in extra]
    entries[b"announce-list"] = codec.encode(
        [[url.encode() for url in tier] for tier in all_tiers])
    if b"announce" not in entries:
        entries[b"announce"] = codec.encode(all_tiers[0][0].encode())

    body = b"".join(codec.encode(key) + value for key, value in sorted(entries.items()))
    return b"d" + body + b"e"


def parse_torrent(data):
    if not data.startswith(b"d"):
        raise TorrentError("That is not a valid torrent file.")
    try:
        entries = _raw_entries(data)
        meta = bencodepy.Bencode().decode(data)
        info = meta[b"info"]

        pieces = info.get(b"pieces")
        if not isinstance(pieces, bytes) or not pieces or len(pieces) % 20:
            raise TorrentError("Only BitTorrent v1 and hybrid torrents are supported.")

        name = _text(info.get(b"name.utf-8") or info.get(b"name")).strip()
        files = _file_list(info, name)
        size = sum(length for _, length in files)
        if not name or not files or size >= 2**63:
            raise TorrentError("The torrent has no usable name or files.")

        info_hash = hashlib.sha1(entries[b"info"]).hexdigest()

        tiers = _tracker_tiers(meta)
        own = list(dict.fromkeys(url for tier in tiers for url in tier))
        defaults = [] if info.get(b"private") == 1 else load_default_trackers()
        extra = [url for url in defaults if url not in own]
        if extra:
            data = _add_trackers(entries, tiers, extra)

        magnet = f"magnet:?xt=urn:btih:{info_hash}&dn={quote(name[:200], safe='')}"
        for url in dict.fromkeys(own[:MAX_OWN_TRACKERS] + defaults):
            magnet += f"&tr={quote(url, safe='')}"
    except TorrentError:
        raise
    except Exception as exc:
        raise TorrentError("That is not a valid torrent file.") from exc

    return {
        "info_hash": info_hash,
        "name": name,
        "size": size,
        "human_size": human_size(size),
        "files": files,
        "magnet": magnet,
        "data": data,
    }