import re
import uuid
from pathlib import Path

from flask import send_file

HASH_RE = re.compile(r"[0-9a-f]{40}")
UNSAFE_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f\x7f\ud800-\udfff]')


class UploadsManager:
    def __init__(self, root):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)

    def path_for(self, info_hash):
        if not HASH_RE.fullmatch(info_hash):
            raise ValueError("Invalid info hash")
        return self.root / info_hash[:2] / info_hash[2:4] / f"{info_hash}.torrent"

    def save(self, info_hash, data):
        target = self.path_for(info_hash)
        temp = target.with_name(f"{info_hash}.{uuid.uuid4().hex}.tmp")

        for attempt in range(3):
            target.parent.mkdir(parents=True, exist_ok=True)
            try:
                temp.write_bytes(data)
                temp.replace(target)
                return target
            except FileNotFoundError:
                if attempt == 2:
                    raise
            finally:
                temp.unlink(missing_ok=True)

    def send_download(self, info_hash, title):
        name = UNSAFE_CHARS.sub("_", title).strip(" .")[:150] or info_hash
        return send_file(self.path_for(info_hash), mimetype="application/x-bittorrent",
                         as_attachment=True, download_name=f"{name}.torrent", max_age=0)

    def delete(self, info_hash):
        target = self.path_for(info_hash)
        target.unlink(missing_ok=True)
        for folder in (target.parent, target.parent.parent):
            try:
                folder.rmdir()  
            except OSError:
                break