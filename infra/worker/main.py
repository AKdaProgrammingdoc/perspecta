"""RQ worker entrypoint (Step 5).

Run:  python -m infra.worker.main
Listens on the "perspecta" queue. Each job is one persona of one audit;
scale out by running more worker processes/containers on the same queue
(autoscaling by queue depth is Step 7, demoed in Step 8).
"""

import logging
import os

import redis
from rq import Queue, Worker

from infra.app.observability import configure_logging


def main() -> None:
    configure_logging(os.environ.get("LOG_LEVEL", "INFO"))
    redis_url = os.environ.get("REDIS_URL", "redis://redis:6379/0")
    connection = redis.Redis.from_url(redis_url)
    queue = Queue("perspecta", connection=connection)
    logging.getLogger(__name__).info(
        "RQ worker starting", extra={"queue": queue.name, "worker_name": os.environ.get("RQ_WORKER_NAME", "auto")}
    )
    # Delayed Retry intervals are moved back to the queue by RQ's scheduler.
    Worker([queue], connection=connection).work(with_scheduler=True)


if __name__ == "__main__":
    main()
