"""Bounded HTTPS availability and read-load probes for the testing deployment."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import math
from pathlib import Path
import time
from urllib.parse import urlsplit
from urllib.request import urlopen


PATHS = (
    "/healthz", "/api/v1/health", "/cold-chain/capture", "/qsr-opening",
    "/warehouse", "/healthcare", "/procops", "/safety-simulator",
)
PROFILES = {"monitor": (1, 2), "load": (10, 6)}
TIMEOUT_S = 10
P95_LIMIT_MS = 5000


def probe(base_url, path):
    started = time.monotonic()
    try:
        with urlopen(base_url + path, timeout=TIMEOUT_S) as response:
            if response.status != 200:
                raise ValueError("unexpected status")
            if path in PATHS[:2]:
                result = json.load(response)
                if result.get("ok") is not True or (path == "/api/v1/health" and result.get("api") != "v1"):
                    raise ValueError("failed health response")
            elif b"<title>" not in response.read(65536).lower():
                raise ValueError("missing page title")
    except (OSError, ValueError) as exc:
        return path, round((time.monotonic() - started) * 1000), type(exc).__name__
    return path, round((time.monotonic() - started) * 1000), None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", required=True)
    parser.add_argument("--profile", choices=PROFILES, default="monitor")
    parser.add_argument("--report", type=Path)
    args = parser.parse_args()
    base = args.base_url.rstrip("/")
    parsed = urlsplit(base)
    if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.path or parsed.query or parsed.fragment:
        parser.error("use the testing HTTPS origin")
    rounds, concurrency = PROFILES[args.profile]
    started = time.monotonic()
    with ThreadPoolExecutor(max_workers=concurrency) as pool:
        results = list(pool.map(lambda path: probe(base, path), PATHS * rounds))
    values = sorted(ms for _, ms, _ in results)
    failures = [{"path": path, "error": error} for path, _, error in results if error]
    elapsed = time.monotonic() - started
    p95 = values[math.ceil(len(values) * .95) - 1]
    summary = {
        "profile": args.profile, "requests": len(results), "concurrency": concurrency,
        "elapsed_seconds": round(elapsed, 2), "requests_per_second": round(len(results) / elapsed, 2),
        "p95_ms": p95, "max_ms": values[-1], "p95_limit_ms": P95_LIMIT_MS, "failures": failures,
        "routes": {
            path: {"max_ms": max(ms for route, ms, _ in results if route == path)}
            for path in PATHS
        },
    }
    report = json.dumps(summary, indent=2)
    print(report)
    if args.report:
        args.report.write_text(report + "\n", encoding="utf-8")
    raise SystemExit(1 if failures or p95 > P95_LIMIT_MS else 0)


if __name__ == "__main__":
    main()

