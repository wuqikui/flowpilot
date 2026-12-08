"""CLI entry: ``python -m evals [options]``.

Examples:
    python -m evals                          # all suites, rule judge
    python -m evals --suites intent          # offline suite only (CI-safe)
    python -m evals --suites rag_retrieval,agent_flow --update-baseline

Exit codes: 0 pass / 1 quality or regression gate failed / 2 backends down.
"""

import argparse
import asyncio
import sys
from pathlib import Path

from evals.datasets import SUITES
from evals.judge import LLMNotConfigured
from evals.runner import DEFAULT_REPORT_DIR, BackendsUnavailable, run_eval


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="evals", description="FlowPilot offline eval runner")
    parser.add_argument(
        "--suites",
        default="all",
        help=f"comma-separated suites ({', '.join(SUITES)}) or 'all'",
    )
    parser.add_argument("--judge", choices=["rule", "llm"], default="rule")
    parser.add_argument("--report-dir", type=Path, default=DEFAULT_REPORT_DIR)
    parser.add_argument(
        "--update-baseline",
        action="store_true",
        help="store current metrics as the regression baseline",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    suites = list(SUITES) if args.suites == "all" else [
        name.strip() for name in args.suites.split(",") if name.strip()
    ]
    unknown = [name for name in suites if name not in SUITES]
    if unknown:
        print(f"unknown suites: {unknown}; available: {SUITES}")
        return 2

    try:
        report = asyncio.run(
            run_eval(
                suites=suites,
                judge_name=args.judge,
                report_dir=args.report_dir,
                update_baseline=args.update_baseline,
            )
        )
    except BackendsUnavailable as exc:
        print(f"[SKIP] {exc}")
        return 2
    except LLMNotConfigured as exc:
        print(f"[ERROR] {exc}")
        return 2

    for name in suites:
        suite = report["suites_result"][name]
        metrics = ", ".join(f"{k}={v}" for k, v in suite["metrics"].items())
        print(f"\n[{name}] {metrics}")
        for failure in suite["threshold_failures"] + suite["regression_failures"]:
            print(f"  GATE FAIL: {failure}")
        for case in suite["cases"]:
            if not case["passed"]:
                print(f"  case {case['id']} FAILED: {'; '.join(case['failures'])}")

    print(f"\nOverall: {'PASS' if report['passed'] else 'FAIL'}")
    print(f"Reports: {args.report_dir / 'report-latest.md'}")
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
