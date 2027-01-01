"""Entry point for bounded, resumable source coverage audits."""
import argparse
from pathlib import Path
import sys
import uuid

from audit import run_audit


def parser():
    p = argparse.ArgumentParser(description="Audit source coverage without publishing database records.")
    sub = p.add_subparsers(dest="command", required=True)
    audit = sub.add_parser("audit", help="Inventory sources and retain resumable response evidence")
    audit.add_argument("--from-season", type=int, required=True)
    audit.add_argument("--to-season", type=int, required=True)
    audit.add_argument("--output", type=Path, default=Path("exports"))
    audit.add_argument("--resume", type=Path, help="Existing audit directory; retains original observations and identity")
    audit.add_argument("--max-requests", type=int, default=100, help="Direct HTTP attempts in this invocation, including retries (default: 100)")
    return p


def main(argv=None):
    p = parser()
    args = p.parse_args(argv)
    if not 2014 <= args.from_season <= 32767 or not 2014 <= args.to_season <= 32767 or args.from_season > args.to_season:
        p.error("seasons must be 2014..32767 and from-season must not exceed to-season")
    if not 1 <= args.max_requests <= 10000:
        p.error("--max-requests must be between 1 and 10000")
    try:
        target = args.resume
        if args.resume:
            report = run_audit(args.resume, args.from_season, args.to_season, args.max_requests, True)
        else:
            directory = args.output / f"audit-{uuid.uuid4()}"
            report = run_audit(directory, args.from_season, args.to_season, args.max_requests)
            target = directory
        print(f"Audit {report['audit_id']} {report['state']}: {target / 'report.json'}")
        print(f"Source checks: {report['summary']}")
        if report.get("resume"):
            print(report["pause_reason"])
            print(f"Resume: {report['resume']}")
        return 1 if report["state"] != "completed" or report["summary"].get("failed", 0) else 0
    except (OSError, ValueError) as exc:
        print(f"audit failed: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
