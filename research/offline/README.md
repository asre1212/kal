# Read-only paper-ledger audit

This source-only utility analyzes authorized original paper logs with $100,000 hypothetical initial capital, a $10,000 reserve and the existing $2,000 combined entry-outlay cap. All results are paper estimates. It reads files and emits JSON to stdout. It cannot place orders, update the ledger, change admission pauses or run a collector.

```sh
python -B scripts/offline_reliability.py --root . > /tmp/paper-audit.json
python -B scripts/offline_reliability.py --root . --envelope > /tmp/paper-audit-envelope.json
python -B -m unittest discover -s tests -v
```

Python 3.12 and the standard library suffice. Inputs are `data/state.json`, `data/config.json` and available JSONL files under `data/observations`. Source hashes bind the exact bytes parsed; code hashes bind dependencies. Both are checked for changes while analyzing. Duplicate JSON keys and nonfinite values fail. Explicit timezone timestamps are compared at integer-nanosecond precision; entry-date cohorts use UTC. Source cash, reservations, closed ownership and fixed capital settings must reconcile. Empty observation coverage remains missing evidence.

## Output meaning

- `baseline` reconstructs terminal net cash, recorded modeled fees, before-fee P/L, entry outlay and descriptive event/date/settlement-fill cohorts. Every recorded basket stays in the baseline. Closed status alone cannot invent a sale. Capital ROI uses the fixed starting capital; return on entry outlay uses repeated entry debits.
- `dated_diagnostics` uses fixed historical boundaries with later repeated events purged. These previously reviewed outcomes remain retrospective. The tool cannot produce an untouched test or promote a strategy.
- `maker_entry_sensitivity` holds submitted order limits fixed under touch, strict trade-through and no-fill assumptions. Shared print volume uses exact rational credits, with no tolerance that can create an extra fill or cross a limit. Integer `after_ns`/`until_ns` fields are authoritative; numeric seconds and fractional-credit displays are approximate. Reversed windows and malformed print flags/prices fail. Incomplete history stays unknown. Print counts cannot verify queue execution or a profitable new-entry portfolio.
- `deadline_inventory_bounds` selects funded baskets from recorded buy debits, so cached cost/P&L fields cannot remove a funded row. It freezes recorded fills through the original holding/trial/market-close cutoff. An exact integer-nanosecond match is required to use a book at that cutoff. Missing/depth-limited inventory receives conditional gross-price and future-fee bounds, rounded outward to the recorded currency quantum. A book one nanosecond later stays unavailable. Point rows exist only when their recorded inventory is fully priced; these are conditional estimates of individual baskets, not funded strategy ROI or executable deadline sales.
- `sampled_max_drawdown` retains the source's sampled statistic. Intraperiod and alternative-policy drawdown remain unidentified.
- `input_sha256`, `code_sha256`, `population_source_ids` and `analysis_period` describe provenance. `--envelope` additionally binds the report payload and common population/context. Hashes establish internal consistency, not authentic sources, data permissions, execution or independence.

## Independent missing-outcome bounds

`offline_bounds.terminal_bounds` respects complementary YES/NO terminal payouts within the same market. Different markets have separate outcomes without assumed event exclusivity. Unavailable/clock-uncertain final outcomes stay unknown. Missing cash or future fee caps withhold the corresponding endpoint. Full-population/funding assumptions are required for portfolio bounds, and an unresolved recorded position cannot supply realized capital ROI even when a hedge has an equal terminal payoff bound.

`cohort_bounds` retains missing rows and hard-limit uncertainty without imputing a mean from winners or producing capital ROI. Its intervals depend on the supplied hard limits. Neither function authenticates recorded inventory/outcomes or verifies executable liquidity.

## Cross-report lineage

`offline_lineage.seal_report` and `verify_chain` check closed input manifests, exact parent bytes, population, period, capital, evidence scope and shared baseline facts. Changed content, missing/stale parents, contradictory money/counts and completion-filtered population contexts fail. Constructed scope cannot become market evidence. Optional raw-artifact checking verifies exact report bytes separately from metadata consistency. Lineage never grants promotion or data-use permission.

## Scope and limitations

The proposed patch contains offline audit/accounting/bounds/lineage source, independently generated synthetic tests and this document. It contains no dataset, quote rows, provider acquisition client, private analysis report, account, credential, runtime application integration, workflow or UI change. This document lives outside the Pages upload directory. Use external data only with applicable authorization; public availability alone does not establish permission.

The broader experimental strategy replay, target/stop reconstruction, Monte Carlo and prospective-screen research are excluded from this PR scope. There is no validated strategy improvement in this patch. Original application code, historical records, risk limits, paused entry gates and schedules remain unchanged. The existing main-branch workflow can collect and publish; this task does not run, modify or authorize that workflow, merge or deploy.
