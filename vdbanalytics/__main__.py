"""Command line entry point."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import psycopg

from .analyze import analyze
from .dashboard import report as build_dashboard
from .inputs import InputError
from .load import load
from .report import render


def main() -> int:
    parser = argparse.ArgumentParser(prog="python -m vdbanalytics")
    commands = parser.add_subparsers(dest="command", required=True)
    loader = commands.add_parser("load", help="Load canonical JSONL into pgvector")
    loader.add_argument("--data", type=Path, required=True, help="Records JSONL path")
    loader.add_argument("--log", type=Path, required=True, help="Access events JSONL path")
    loader.add_argument("--mapping", type=Path, help="YAML field-name mapping")
    loader.add_argument("--out", type=Path, default=Path("out"))
    analyzer = commands.add_parser("analyze", help="Run data-quality, governance and usage checks on one load")
    analyzer.add_argument("--metrics", type=Path, default=Path("metrics.yaml"),
                          help="Metric specification (default: metrics.yaml)")
    analyzer.add_argument("--run-id", help="Load to analyze (default: latest completed load)")
    analyzer.add_argument("--as-of", help="ISO 8601 assessment time with offset (default: now in UTC)")
    analyzer.add_argument("--stale-days", type=float, help="Override the record age limit in metrics.yaml")
    analyzer.add_argument("--source-deletions", type=Path,
                          help="JSON array of confirmed deleted sources with collection and source_id")
    analyzer.add_argument("--log-coverage", type=Path, help="JSON observation window and log coverage")
    analyzer.add_argument("--out", type=Path, default=Path("out"))
    reporter = commands.add_parser("report", help="Build HTML from findings and scorecard")
    reporter.add_argument("--in", dest="source", type=Path, required=True)
    reporter.add_argument("--out", type=Path, required=True)
    dashboard = commands.add_parser("dashboard", help="Build a complete interactive HTML dashboard")
    dashboard.add_argument("--in", dest="source", type=Path, required=True)
    dashboard.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    try:
        if args.command == "load":
            print(json.dumps(load(args.data, args.log, args.mapping, args.out), indent=2))
        elif args.command == "analyze":
            result = analyze(args.metrics, args.out, args.run_id, as_of=args.as_of,
                             stale_days=args.stale_days, source_deletions=args.source_deletions,
                             log_coverage=args.log_coverage)
            result.update(render(args.out, args.out / "report.html"))
            result.update(build_dashboard(args.out, args.out / "dashboard.html"))
            print(json.dumps(result, indent=2))
        elif args.command == "report":
            print(json.dumps(render(args.source, args.out), indent=2))
        else:
            print(json.dumps(build_dashboard(args.source, args.out), indent=2))
        return 0
    except InputError as exc:
        print(f"Input error: {exc}", file=sys.stderr)
        return 2
    except OSError as exc:
        print(f"File error: {exc}", file=sys.stderr)
        return 1
    except psycopg.Error as exc:
        # Driver errors can contain connection details or raw row values.
        print(f"Database error ({type(exc).__name__}).", file=sys.stderr)
        return 1
    except Exception as exc:
        label = {"load": "loader", "analyze": "analysis", "report": "report",
                 "dashboard": "dashboard"}[args.command]
        print(f"Unexpected {label} error ({type(exc).__name__}).", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
