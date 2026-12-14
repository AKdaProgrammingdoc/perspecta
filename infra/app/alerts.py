"""Provider-neutral operational alerts for terminal worker failures."""

import json
import logging
import os
from datetime import datetime, timezone
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

logger = logging.getLogger(__name__)


def notify_worker_failure(
    *, audit_id: str, persona: str, failure_class: str, retries_exhausted: bool
) -> bool:
    """Send a compact JSON alert when configured; never disrupt RQ handling."""
    webhook_url = os.environ.get("OPS_ALERT_WEBHOOK_URL", "").strip()
    if not webhook_url:
        logger.error(
            "worker failure alert is not configured",
            extra={
                "event": "worker_failure_alert_unconfigured",
                "audit_id": audit_id,
                "persona": persona,
                "failure_class": failure_class,
            },
        )
        return False

    payload = {
        "event": "worker_failure",
        "audit_id": audit_id,
        "persona": persona,
        "failure_class": failure_class,
        "retries_exhausted": retries_exhausted,
        "occurred_at": datetime.now(timezone.utc).isoformat(),
    }
    try:
        parsed_url = urlsplit(webhook_url)
        if (
            parsed_url.scheme != "https"
            or not parsed_url.hostname
            or parsed_url.username
            or parsed_url.password
            or parsed_url.fragment
        ):
            raise ValueError("alert endpoint must be an absolute HTTPS URL")
        timeout = max(1.0, float(os.environ.get("OPS_ALERT_TIMEOUT_S", "3")))
        request = Request(
            webhook_url,
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urlopen(request, timeout=timeout) as response:  # noqa: S310 - operator-configured endpoint
            if not 200 <= response.status < 300:
                raise RuntimeError(f"alert endpoint returned HTTP {response.status}")
    except Exception as exc:  # noqa: BLE001 - delivery must not mask the worker failure
        # Exceptions from urllib can include the full endpoint URL, which may
        # contain a provider token in its path. Keep credentials out of logs.
        logger.error(
            "worker failure alert delivery failed",
            extra={
                "event": "worker_failure_alert_delivery_failed",
                "audit_id": audit_id,
                "persona": persona,
                "failure_class": failure_class,
                "delivery_error_type": type(exc).__name__,
            },
        )
        return False

    logger.warning(
        "worker failure alert delivered",
        extra={"event": "worker_failure_alert_sent", "audit_id": audit_id, "persona": persona},
    )
    return True
