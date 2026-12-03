# mcp-fixture-diff

Record a local MCP server and compare its tool contracts and behavior across versions using deterministic offline fixtures.

[中文导读](docs/README.zh-CN.md)

## Why use it?

MCP conformance checks whether a server follows the protocol. A schema-only diff can catch a newly required argument. Both versions of a tool can also return a valid number while silently changing its scale from milliseconds to seconds. This tool checks trace integrity, compares the advertised tool inputs, and compares paired calls against the baseline and optional business rules.

~~~text
local stdio server -> record -> baseline and candidate JSONL traces
                                          |
                                 validate MCP exchanges
                                          |
                             tool contracts + call outcomes
                                          |
                            terminal / Markdown / JSON report
~~~

## Quickstart

From a checkout with Python 3.10 or later:

~~~sh
python -m pip install -e .
mcp-fixture-diff demo
mcp-fixture-diff eval --strict
~~~

The demo launches both bundled servers and verifies the expected regressions. Its report shows exit `1` for the diff, and the demo command exits `0` when those regressions are reproduced. Use `demo --output-dir demo-output` to retain the artifacts. The checked-in [trace pair](examples/recorded_traces/) was captured from the same servers with `record`.

### Record and compare your own versions

Use one JSON call plan for both servers. Each entry supplies a tool `name` and an optional `arguments` object. See the [demo call plan](examples/calls/demo_calls.json).

~~~sh
mcp-fixture-diff record --calls calls.json --source baseline --output before.jsonl -- python old_server.py
mcp-fixture-diff record --calls calls.json --source candidate --output after.jsonl -- python new_server.py
mcp-fixture-diff diff before.jsonl after.jsonl --format markdown --output report.md --fail-on-indeterminate
~~~

The command after `--` runs locally as supplied. Recording stores the wire messages, including arguments and results. Use safe input data for your tools and review the trace before sharing it. Recorder metadata contains a source label, format version and MCP version. It does not include the executable path or capture time.

| Diff exit | Meaning |
| ---: | --- |
| 0 | No breaking or protocol findings. Indeterminate findings are allowed by default. |
| 1 | Breaking change detected. |
| 2 | Indeterminate finding with `--fail-on-indeterminate`. |
| 3 | Trace/protocol integrity failure or operational input error. |

The diff checks exit conditions in the order 3, 1, 2, 0.

### Apply business rules

Pass `--rules rules.json`. Object member names `request_id`, `timestamp`, and `duration_ms` are ignored recursively in results by default. A top-level `ignore_keys` array replaces that default. Per-tool settings use JSON Pointers relative to the decoded result. `unordered_lists` sorts specified lists for comparisons. `tolerances` maps numeric pointers to `absolute` and/or `relative`. Allowed drift is the greater of the absolute tolerance and the relative tolerance multiplied by the magnitude of the baseline. Use `ignore_paths` for specific volatile values.

`invariants` checks the original candidate payload for successful paired calls. Each rule takes a `path` and supports `equals`, `unit` (a literal unit label), `min`, `max`, `min_length`, `max_length`, and `sorted` (`ascending` or `descending` for scalar numeric or string lists). An optional `when_arguments` object selects calls by exact values of the specified arguments. See the [demo rules](examples/rules/demo_rules.json).

### Demo report excerpt

| Category | Severity | Check | Path | Finding |
| --- | --- | --- | --- | --- |
| STRUCTURAL | BREAKING | required-added | /tools/search_inventory/inputSchema/region | Input is newly required. |
| SEMANTIC | BREAKING | numeric-drift | /calls/1/query_metrics/latency | Value changed from 250 to 0.25, outside tolerance. |
| SEMANTIC | BREAKING | outcome-changed | /calls/2/query_metrics | Call outcome changed from tool-error to success. |

[Full generated report](examples/sample_report.md)

## Offline benchmark

Measured locally with `mcp-fixture-diff eval --strict` on the 18 labeled trace pairs in the [benchmark manifest](fixtures/benchmark/manifest.json). Both methods use the same trace validator and input-schema checks. The full method adds call comparisons and optional business rules. The six holdout cases are a separate, checked-in split with visible labels so anyone can reproduce the run.

| Split | Method | Accuracy | False positives | False negatives | Indeterminate |
| --- | --- | ---: | ---: | ---: | ---: |
| dev | schema-only | 8/12 (66.67%) | 0 | 4 | 1 |
| dev | mcp-fixture-diff | 12/12 (100.00%) | 0 | 0 | 1 |
| holdout | schema-only | 5/6 (83.33%) | 0 | 1 | 2 |
| holdout | mcp-fixture-diff | 6/6 (100.00%) | 0 | 0 | 2 |

Accuracy is the fraction of exact four-way outcome matches (compatible, breaking, protocol, indeterminate). False positives count compatible fixtures flagged as breaking or protocol-invalid. False negatives count breaking or protocol-invalid fixtures classified as compatible or indeterminate. The indeterminate column counts abstentions, including correctly labeled cases. The benchmark is a small synthetic regression suite. Strict mode evaluates twice, compares rendered bytes, and fails if a full-engine prediction differs from its label. Use `--format json` for per-case predictions.

## Scope and non-goals

- MCP `2025-11-25`, local stdio with one request in flight. The recorder handles initialization, the initialized notification, paginated tool discovery and tool calls. Remote transport, server-initiated traffic, concurrency, and other MCP capabilities are outside this tool's scope.
- The loader checks this recorder's JSONL exchange format and the captured sequence. A successful check covers that exchange sequence. It does not certify general MCP conformance or discover pages that a server omitted without advertising a continuation cursor.
- Schema checks cover a conservative subset of documented inputs. New optional inputs are assessed for callers using documented baseline arguments. Changes involving composition, references, patterns or other unsupported keywords may require manual review and are marked `INDETERMINATE`. Changed output schemas likewise require review. There is no general JSON Schema validator or implication solver.
- Call comparison pairs the tool name, canonical arguments and occurrence number. Unmatched calls are indeterminate. Results use `structuredContent` when present and otherwise decode JSON text blocks, preserving plain text and other content blocks. The three outcome channels are success, tool-reported failure, and top-level JSON-RPC error. Only recorded inputs and explicit rules are covered. There is no automatic unit inference, conversion, workload generation, or credential redaction.

Run the tests with `python -m unittest discover -s tests -v`. The package and tests use the standard library at runtime. Setuptools is used to build and install the package.

[MIT License](LICENSE)
