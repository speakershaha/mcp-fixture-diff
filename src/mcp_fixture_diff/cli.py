"""Command line entry points."""
import argparse
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

from . import __version__, diff_traces, record_trace
from .benchmark import evaluate, format_table
from .reporter import json_report, markdown, terminal


def _assets(name: str) -> Path:
    package = Path(__file__).resolve().parent
    installed = package / "_assets" / name
    return installed if installed.is_dir() else package.parents[1] / name


def _write(text: str, path: Path) -> None:
    path.write_bytes(text.encode("utf-8"))


def _demo(output: Path) -> int:
    examples = _assets("examples")
    output.mkdir(parents=True, exist_ok=True)
    paths = []
    for version in ("v1", "v2"):
        path = output / f"{version}_live.jsonl"
        record_trace([sys.executable, str(examples / "demo_servers" / f"server_{version}.py")],
                     examples / "calls" / "demo_calls.json", path, source=f"demo-{version}")
        paths.append(path)
    report = diff_traces(*paths, rules=examples / "rules" / "demo_rules.json")
    _write(markdown(report), output / "sample_report.md")
    print(terminal(report), end="")
    expected = {"required-added", "numeric-drift", "outcome-changed",
                "field-added", "optional-parameter-added"}
    if report.exit_code() != 1 or not expected <= {item.code for item in report.findings}:
        print("Demo did not reproduce the expected findings.", file=sys.stderr)
        return 3
    return 0


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="mcp-fixture-diff")
    parser.add_argument("--version", action="version", version=__version__)
    commands = parser.add_subparsers(dest="action", required=True)

    diff = commands.add_parser("diff", help="compare two recorded traces")
    diff.add_argument("baseline", type=Path)
    diff.add_argument("candidate", type=Path)
    diff.add_argument("--rules", type=Path)
    diff.add_argument("--format", choices=("terminal", "markdown", "json"), default="terminal")
    diff.add_argument("--output", type=Path)
    diff.add_argument("--fail-on-indeterminate", action="store_true")

    record = commands.add_parser("record", help="record a local MCP stdio server")
    record.add_argument("--calls", type=Path, required=True)
    record.add_argument("--output", type=Path, required=True)
    record.add_argument("--source", default="local-stdio")
    record.add_argument("--timeout", type=float, default=5.0)
    record.add_argument("server", nargs=argparse.REMAINDER, help="-- executable [arguments...]")

    demo = commands.add_parser("demo", help="run both demo servers and verify the findings")
    demo.add_argument("--output-dir", type=Path)

    benchmark = commands.add_parser("eval", help="evaluate the bundled offline benchmark")
    benchmark.add_argument("--format", choices=("markdown", "json"), default="markdown")
    benchmark.add_argument("--strict", action="store_true",
                           help="verify repeatability and compare all predictions with the labels")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _parser()
    args = parser.parse_args(argv)
    try:
        if args.action == "diff":
            report = diff_traces(args.baseline, args.candidate, rules=args.rules)
            render = {"terminal": terminal, "markdown": markdown, "json": json_report}[args.format]
            result = render(report, args.fail_on_indeterminate)
            if args.output:
                _write(result, args.output)
            else:
                print(result, end="")
            return report.exit_code(args.fail_on_indeterminate)
        if args.action == "record":
            command = args.server
            if not command or command[0] != "--" or len(command) == 1:
                parser.error("record requires -- followed by the server executable and arguments")
            trace = record_trace(command[1:], args.calls, args.output,
                                 source=args.source, timeout=args.timeout)
            print(f"Recorded {len(trace.tools)} tools and {len(trace.calls)} calls.")
            return 0
        if args.action == "demo":
            if args.output_dir:
                return _demo(args.output_dir)
            with TemporaryDirectory(prefix="mcp-fixture-demo-") as directory:
                return _demo(Path(directory))

        root = _assets("fixtures") / "benchmark"
        result = evaluate(root)

        def render(value: dict) -> str:
            if args.format == "json":
                return json.dumps(value, sort_keys=True, indent=2) + "\n"
            return format_table(value)

        output = render(result)
        print(output, end="")
        if args.strict:
            repeat = render(evaluate(root))
            if repeat.encode("utf-8") != output.encode("utf-8"):
                print("Benchmark output changed between runs.", file=sys.stderr)
                return 1
            failures = [case["id"] for case in result["cases"]
                        if case["mcp-fixture-diff"] != case["expected"]]
            if failures:
                print("Benchmark label mismatches: " + ", ".join(failures), file=sys.stderr)
                return 1
        return 0
    except (OSError, ValueError, RecursionError) as exc:
        print(f"mcp-fixture-diff: {exc}", file=sys.stderr)
        return 3
