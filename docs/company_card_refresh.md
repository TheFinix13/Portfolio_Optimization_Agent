# Weekly company-card refresh

Spec: brain-box `life/finance-research/company-card-spec-2026-10.md` (sections 4 to 9). Analysis, not advice.

The refresh keeps `cards/<TICKER>.json` current: the file the hub reads to decide whether a card can feed the "one new name per quarter" slot. It never writes verdict text, sizes or conditions. Claude re-reads those at the quarterly review.

## Run it

```
python -m app.agent.refresh_cards                         # dry run: shows what would change, writes nothing
python -m app.agent.refresh_cards --tickers QWBX,QMPX       # dry run, two names
python -m app.agent.refresh_cards --apply                 # write the cards and the fetch cache
python -m app.agent.refresh_cards --apply --offline       # cache only, no network
python3 scripts/refresh_company_cards.py --apply          # same CLI as a script
```

With no `--tickers` it refreshes every `cards/*.json` that exists, or QWBX, QMPX, QMWX and QKRX when there are none. Exit code is 1 if any ticker failed (no price data, unreadable card), so a scheduler can see it.

## Where things live (all private, all gitignored)

| What | Where |
|---|---|
| Cards | `<PORTFOLIO_PRIVATE_DIR>/cards/<TICKER>.json`, beside the markdown card |
| Fetch cache | `<PORTFOLIO_PRIVATE_DIR>/card_cache/<TICKER>.{yahoo,sec}.json` (UTC fetch stamp inside) |
| Seed cache (read only) | `<PORTFOLIO_PRIVATE_DIR>/research_cache/`, used when the refresh has no cache of its own |
| If the private path is missing | `data/private/cards/` and `data/private/card_cache/` in this repo (gitignored) |

Writing anywhere else inside the repo is refused. No holdings file is read, so no balance can reach a card; the writer also rejects any key that names a balance and warns on odd dollar amounts in text.

## What a Sunday run does

1. Reads each card (or seeds a new one: the verdict word is copied from the markdown card, everything else is left for Claude).
2. Gets prices from the Yahoo chart API and facts from SEC EDGAR companyfacts. A cache younger than 12 hours (Yahoo) or 6 days (SEC) is used as is. A failed fetch falls back to the older cache and says so in `refresh.yahoo` / `refresh.sec`. SEC calls use a placeholder User-Agent and stay under five requests a second.
3. Computes by code: last close, 52-week range (raw closes), the six worst daily moves of the last 400 days, share-count history, debt found or not, dividend cover.
4. Writes only the fields it owns, then reports per ticker.

| Card field | Meaning |
|---|---|
| `as_of`, `data_dates` | Run date; last price date; latest filing date and form; fetch stamps. The hub treats a card older than 14 days as not eligible. |
| `market` | `last_close`, `hi52`, `hi52_date`, `lo52`, `pct_below_hi52`, `range_comparable` |
| `worst_days` | Each row has an event (from the card's own `events` list or a Yahoo corporate action on that date) or "reason not found". Unexplained rows are also written to `not_found`. |
| `share_count` | `status` (checked / unverified), `break`, and the events behind it |
| `fundamentals` | `debt` (found, or "not found" with `debt_total` null, never zero), `dividend_cover` (`reported`, `estimate`, `not applicable`, `not found`) |
| `flags` | Machine flags: `SHARE_COUNT_BREAK`, `NOT_FOUND_DEBT`, `SHARE_COUNT_UNVERIFIED`. Other flags (for example `DATA_CONFLICT`) are kept as written. |
| `units_per_step` | `steps_usd` divided by the last close |
| `verdict_check_due`, `verdict_check_reasons` | See below |

## Rules the code applies

- **Share-count break (QKRX).** Shares outstanding, or a Yahoo split, changing by more than 30 percent within 400 days sets `SHARE_COUNT_BREAK`. The card then has `multiples_blank: true` (any `multiples` object is nulled), `market.range_comparable: false`, and a withheld dividend cover. A change of 5 percent or more that is not a break is recorded as an event and raises a verdict check. If the share history is missing (QMWX has no `dei` shares in the feed), the card gets `SHARE_COUNT_UNVERIFIED` and any earlier break flag is kept.
- **Debt.** No debt tag in the feed writes "not found" and sets `NOT_FOUND_DEBT`. If Claude reads the figure from the interim report, put its citation in the card as `debt_manual_source` and the flag stops being raised.
- **Dividend cover.** Free cash flow over cash dividends paid for the latest fiscal year. With no cash-dividend tag it is dividend per share times diluted shares and is labelled `estimate`.
- **Verdict check due.** Raised, never lowered, by: a single-day move of 8 percent or more since the last refresh, a new 10-K/10-Q/20-F filed since the last refresh, a share-count change of 5 percent or more, a dividend per share change of 1 percent or more, or `next_review_date` reached. Whoever reviews the verdict sets `verdict_check_due` back to `false`. The refresh only says when to look; it does not judge guidance, which needs a person.
- **Stale cards.** Cards not refreshed in a run and older than 7 days are listed at the end of the report.

## Scheduling on Sunday

The run takes seconds, so no heartbeat monitor is needed. A launchd or cron entry on the Mac (M3 host later) is enough:

```
0 7 * * 0  cd "/Users/the1finix/Documents/GitHub/multi-broker portfolio hub" && .venv/bin/python -m app.agent.refresh_cards --apply >> "$PORTFOLIO_PRIVATE_DIR/card_refresh.log" 2>&1
```

Set `PORTFOLIO_PRIVATE_DIR` in the entry (cron has no shell profile). After the run, read the log: a `ERROR` line or a new `verdict_check_due: True` is the signal to open the card with Claude. Quarterly: Claude edits verdict, sizes and conditions in the card, records the change in the markdown card's "Verdict history", and clears the check.

## Tests

`python -m pytest tests/test_card_data.py tests/test_refresh_cards.py` (spec section 9: break flag and blank multiples, "not found" never zero, "estimate" label, worst-day rows, no balances; plus dry run vs apply, idempotence, sticky check, fallbacks). All fixtures are invented and served through an injected fake network function, so CI needs no network and never reads the private dataset.

## Not built yet

Revenue, margins, TTM sums, own-history multiples, peer tables and the bootstrap intervals (spec section 6) stay in the private pipeline (`portfolio-breakdown-2026-10/card_data.py`, `research_metrics.py`). `pct_of_book_per_step` needs the private holdings and is left as Claude wrote it.
