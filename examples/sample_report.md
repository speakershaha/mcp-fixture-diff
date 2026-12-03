# MCP fixture diff

Exit 1 | structural 1 | semantic 4 | protocol 0 | indeterminate 0 | compatible 2

| Category | Severity | Check | Path | Finding |
| --- | --- | --- | --- | --- |
| COMPATIBLE | INFO | optional-parameter-added | /tools/query_metrics/inputSchema/host | A new optional input is available to callers. |
| STRUCTURAL | BREAKING | required-added | /tools/search_inventory/inputSchema/region | Input is newly required. |
| COMPATIBLE | INFO | field-added | /calls/1/query_metrics/cache_hit | Result field was added. |
| SEMANTIC | BREAKING | numeric-drift | /calls/1/query_metrics/latency | Value changed from 250 to 0.25, outside tolerance. |
| SEMANTIC | BREAKING | invariant-min | /calls/1/query_metrics/latency | Candidate violates min invariant (expected 100). |
| SEMANTIC | BREAKING | outcome-changed | /calls/2/query_metrics | Call outcome changed from tool-error to success. |
| SEMANTIC | BREAKING | outcome-changed | /calls/3/search_inventory | Call outcome changed from success to tool-error. |
