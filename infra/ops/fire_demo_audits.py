"""Submit a burst of mocked audits for the local worker-scaling demonstration."""

import argparse
import json
import urllib.error
import urllib.request


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--count", type=int, default=10)
    parser.add_argument("--api", default="http://127.0.0.1:8000")
    parser.add_argument("--url", default="https://example.com")
    parser.add_argument("--task", default="Find the main page heading and report it")
    args = parser.parse_args()
    if not 1 <= args.count <= 100:
        parser.error("--count must be between 1 and 100")

    payload = json.dumps(
        {"url": args.url, "task": args.task, "personas": ["blind", "low_vision", "elderly_tamil"]}
    ).encode("utf-8")
    for number in range(1, args.count + 1):
        request = urllib.request.Request(
            f"{args.api.rstrip('/')}/api/audits",
            data=payload,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=10) as response:
                result = json.loads(response.read().decode("utf-8"))
                print(f"{number:02d}/{args.count}: audit_id={result['audit_id']}")
        except (urllib.error.URLError, KeyError, json.JSONDecodeError) as exc:
            raise SystemExit(f"audit {number} could not be submitted: {exc}") from exc


if __name__ == "__main__":
    main()
