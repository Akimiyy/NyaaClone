import os
from pathlib import Path

bind = os.environ.get("BIND", "127.0.0.1:8000")

workers = int(os.environ.get("WEB_CONCURRENCY", "2"))
worker_class = "gthread"
threads = 4

preload_app = True

timeout = 60
keepalive = 5
max_requests = 2000
max_requests_jitter = 200

if Path("/dev/shm").is_dir():
    worker_tmp_dir = "/dev/shm"

accesslog = "-"
errorlog = "-"