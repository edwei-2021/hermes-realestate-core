"""Manual one-navigation diagnostic. Never called by the scheduled scanner.

Example:
  python scripts/diagnose_render.py --url https://example.test/page \
      --selector '.card' --out /private/task-123/diag
The L0 sidecar checkout and UDS socket are selected by HERMES_EGRESSD_REPO
and EGRESSD_SOCK, exactly as in the existing managed_browser client.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from realestate.managed_browser import render  # noqa: E402
from realestate.render_diag import DiagnosticCollector  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", required=True)
    parser.add_argument("--selector", required=True)
    parser.add_argument("--out", type=Path, required=True,
                        help="private, task-owned diagnostic directory")
    parser.add_argument("--raw-out", type=Path,
                        help="explicit restricted raw evidence directory")
    parser.add_argument("--settle-s", type=float, default=1.0)
    args = parser.parse_args()
    if args.settle_s < 0:
        parser.error("--settle-s must be nonnegative")
    sink = DiagnosticCollector(args.out, selector=args.selector,
                               raw_dir=args.raw_out)
    render(args.url, settle_s=args.settle_s, diagnostic_sink=sink)
    # Only the task-owned artifact path is reported; no page content is printed.
    print(json.dumps({"diagnostic_dir": str(args.out)}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
