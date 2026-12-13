"""Queue-depth autoscaling demo for local Docker Compose workers.

Run from the repository root with Docker Desktop and the stack already up:
    python -m infra.worker.autoscale_local

This is a local demonstration controller, not a production autoscaler. The
host-side controller uses the published Redis port and scales only the worker
service. Workers are capped to protect the laptop.
"""

import math
import os
import subprocess
import time
from pathlib import Path

import redis
from rq import Queue, Worker


def main() -> None:
    repo_root = Path(__file__).resolve().parents[2]
    redis_url = os.environ.get("REDIS_URL", "redis://localhost:6379/0")
    min_workers = max(1, int(os.environ.get("MIN_WORKERS", "1")))
    max_workers = max(min_workers, int(os.environ.get("MAX_WORKERS", "3")))
    jobs_per_worker = max(1, int(os.environ.get("JOBS_PER_WORKER", "2")))
    interval_s = max(2, int(os.environ.get("AUTOSCALE_POLL_SECONDS", "5")))
    connection = redis.Redis.from_url(redis_url, socket_connect_timeout=2, socket_timeout=2)
    queue = Queue("perspecta", connection=connection)
    current = min_workers

    print(f"Watching queue '{queue.name}'; workers {min_workers}..{max_workers}; Ctrl+C to stop")
    while True:
        try:
            queued = queue.count
            workers = Worker.all(connection=connection, queue=queue)
            busy = sum(1 for worker in workers if worker.get_state() == "busy")
            desired = min(max_workers, max(min_workers, math.ceil((queued + busy) / jobs_per_worker)))
            if desired != current:
                print(f"queue={queued} busy={busy}: scaling workers {current} -> {desired}")
                subprocess.run(
                    ["docker", "compose", "up", "-d", f"--scale", f"worker={desired}", "worker"],
                    cwd=repo_root,
                    check=True,
                )
                current = desired
            else:
                print(f"queue={queued} busy={busy} workers={current}")
        except (redis.RedisError, subprocess.CalledProcessError) as exc:
            print(f"autoscaler error: {type(exc).__name__}: {exc}")
        time.sleep(interval_s)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("local autoscaler stopped")
