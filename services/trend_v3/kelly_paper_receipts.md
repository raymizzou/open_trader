# Private Kelly receipt import

From `services/trend_v3`, use the service's Python environment and set
`PYTHONPATH=src`. Supply the official report data root, the Taipei report
date, the frozen revision, and that revision's source commit. Keep the
execution DB at its existing path. Both the original and holdings-enabled
execution stores are read-only inputs. Create a separate owner-only directory
(mode `0700`) for the Kelly DB and private receipts. Formal commands reject the
fabricated Kelly demo DB. Ledger filenames end in `.sqlite`. Use absolute paths
for the evidence.

```sh
umask 077
PYTHONPATH=src python -m trend_v3.kelly_paper init \
  --root "$report_root" --date "$report_date" --revision "$report_revision" \
  --release "$report_source_commit" --execution-db "$execution_db" --ledger "$kelly_db"
```

Use `inspect` with the same arguments for current counts. Use `sync` with
those arguments and `--receipts "$receipt_manifest"` to import reviewed
receipts. `sync` without a manifest reports counts and leaves events alone.
The execution DB is read-only. The report scope filters the counts by exact
opening date, revision and evidence digest. An accepted order can have zero
fills. Orders with a nonzero reported fill need detailed deals. Closed rounds
with incomplete fee evidence have unknown net P&L and contribute no sample.

## Opening attribution before an exit

A verified opening receipt can create its round before any exit exists. For a
report with the frozen daily-observation contract, the importer rechecks that
contract and its independent original sources, then uses the unique qualified
opening group and exact frozen report reference. Legacy `watch_eligible` and
`selected_new_position` flags are not required by this newer contract. Invalid,
conflicting or ambiguous new evidence fails closed; it cannot fall back to
legacy attribution. Reports without the new contract retain the strict legacy
board, membership, selection and approval checks.

Continue to use the opening report's date, revision and release when importing
supplementary sales. Each separate broker order needs its own order ID, native
deals and verified before/after position. For example, a buy of 300 at 10, a
separate sale of 100 at 11 and another sale of 200 at 9.51 leave 300, 200 and 0
shares at the three stages. These are three orders, not partial fills of one
sell order. The final sale closes the round, but the gross gain of 2 does not
establish a net sample. Complete order fees of 2, 1 and 2 produce net P&L of
−3 on an opening base of 3,000 (−0.10%), counted once in the original group.
Until all fees are verified, net P&L remains unknown. Replaying broker exports,
manual copies and the same settlement keeps the original round and deal IDs.
The import records these receipts; it does not place supplementary orders or
infer a take-profit instruction.

## Collect Binance Demo perpetual receipts

Use the original opening report's date, revision and release. The collector
reads the official execution DB and follows linked trims and full closes across
revisions. Create an owned output directory with mode `0700`.

```sh
PYTHONPATH=src python -m trend_v3.kelly_paper collect-binance \
  --root "$report_root" --date "$report_date" --revision "$report_revision" \
  --release "$report_source_commit" --execution-db "$execution_db" \
  --output-dir "$receipt_dir"
```

The collector sends only GET requests to Binance Demo USDT perpetual endpoints.
It defaults to the private `~/.config/trend-v3/paper-entry/binance-demo.json`
credential file and the configured HTTPS proxy. Use `--credentials` and
`--proxy` to select different values. Review the private `binance-raw.json`
and `binance-normalized.json`, then pass `binance-manifest.json` to `sync`.
Each file has mode `0600`. The files contain the hashed account identity and
redacted broker evidence.

Binance orders use the same bindings below with `broker: "Binance"`,
`environment: "SIMULATE"`, `account_market: "CRYPTO"`, `product: "crypto"`,
and `currency: "USDT"`. Use the broker's 64-character lowercase hexadecimal
account identity. Order, deal, checkpoint and supplementary position quantities
are exact decimal strings. A deal can also carry decimal string `notional`,
which must equal price times quantity times the contract multiplier.

Binance settlements add `funding_fees` to the settlement fields below. Each
executed order's signed decimal fee is positive for a charge or negative for a
rebate. Each funding record supplies `tran_id`, `occurred_at` and signed decimal
`amount`. Collected funding also includes `exchange_at`, the exchange time
within the verified holding window. Positive funding is received and negative
funding is paid. For a verified flat round, the collector corroborates
trade commissions against
income records and attributes funding within the verified holding window. An
empty funding list and a fee of `"0"` mean confirmed zero. Unverified costs
keep the round pending. The first `confirmed_at` records collection time.
Funding discovered on a later collection uses that collection time for
`occurred_at` in the receipt. The ledger exposes settlement and later
collected funding from the time each first enters that ledger. Replays retain
the original ledger event times. When importing a later funding adjustment,
retain the original `confirmed_at` and all previously imported adjustments.

## Prepare receipt evidence

Use the original SIMULATE account export or another original broker document.
The operator must compare the normalized rows with the original. Record only
values the document establishes, including the environment, account, exact
executed quantities and actual execution timestamps. Retain all three kinds
of files privately with mode `0600` in the same directory. Each reference
described below is a JSON object with `file` (basename) and `sha256` (hex
digest of the file bytes). Compute the digests after writing each file.

1. Keep the **original broker document**. Keep the order/deal history, position
   evidence for a manually documented action, or complete fee statement as
   applicable.
2. Write a **normalized document** with `schema` set to
   `trend-v3-kelly-document-v1`, `source` set to `broker_export` or
   `manual_document`, and `original` referencing the original file. Put its
   records in an `orders` or `settlements` array. The importer verifies
   both digests and checks the normalized records against the official store
   and ledger. The operator verifies what the original document says.
3. Write a **manifest** with `schema` set to `trend-v3-kelly-receipts-v1`
   and two arrays, `orders` and `settlements`. Each order binding has
   `order_id` and `proof` referencing the normalized document. Include
   `attempt` (the official execution-store token) for official orders.
   Include `opening_order_id` for supplementary orders or a retry that
   continues an existing opening. Each settlement binding has
   `opening_order_id` and `proof`. The manifest binds records. Order and
   fee values come from the normalized documents.

A normalized **order** row has `broker: "Futu"`, `environment: "SIMULATE"`,
`account_id` (decimal string), `account_market` (the original trade account
market), `order_id`, `code` (routed contract or security code), `product`,
`currency`, `side` (`buy` or `sell`), `order_quantity`, `state`
(`active`, `filled` or `cancelled`), `filled_quantity`, and
`filled_notional` (exact decimal text in the order currency). Quantities
are JSON integers. Its `deals` array contains `deal_id`, `executed_at`
(ISO 8601 with UTC offset), `quantity`, and `price` (decimal text).
Notional includes the authorized contract multiplier. If the broker provides
cumulative history, include ordered `checkpoints` with each snapshot's
`filled_quantity` and `filled_notional`. Each checkpoint must match the
exact detailed deal prefix. Use an empty deal list for an aggregate record
with no verified execution details. No fills are created from that aggregate.

For an opening already recorded in a round, include its official order and
all previously imported deals when submitting an update. Use the same native
deal IDs in a broker export and a manually normalized document. Supplementary
orders must prove the start and end net position through `position_before`
and `position_after` (signed integers, short is negative) in the broker
record. A supplementary order may add to, reduce, or close a verified
position. Keep the entire sequence and anchor it to its original opening
order. The importer fails closed if it cannot establish an unambiguous
sequence or if the position crosses zero. A supplementary document does not
authorize or place an order.

For an official held-stock exit, run the same `sync` command against the
**opening** report date, revision, and release. Include the original opening
order binding, any verified opening retries, and all their deals. Give the
exit order its own official `attempt`
and set `opening_order_id` to the original broker order ID. The importer
checks the exit plan, its report, the original discipline artifact and the
broker order and deals. It can establish the round from an older official
opening fill when the starting Kelly ledger is empty. For settlement it also
requires an independent confirmed flat position covering both actual orders.
Import new partial details with the existing deal IDs and the full cumulative
deal history. Missing fees, missing deals or unverified flat inventory keep
the round out of the confirmed sample count.

A normalized **settlement** row has `opening_order_id`, `broker: "Futu"`,
`environment: "SIMULATE"`, `account_id`, `account_market`, `currency`,
`confirmed_at` (ISO 8601 with UTC offset), and `fees`, an object naming
every executed order in the closed round and its confirmed fee in decimal
text. Record a known zero as `"0"`. Wait for complete fee evidence and
terminal order states before submitting settlement. An import either
commits the validated receipt package together or rolls it back.

For a fee billed in another currency, the entry in `fees` is an object
with `amount` (signed exact decimal text, positive for a charge and
negative for a rebate), `currency` (the billed currency), and `fx` (the
file and SHA-256 reference for a normalized document retaining the original
conversion proof). Its `fee_conversions` array must have one matching row
per order. Each row contains these fields.

- `opening_order_id`, `order_id`, `broker`, `environment`, `account_id`, and
  `account_market` bind the conversion to the same settlement and order.
- `confirmed_at` matches the settlement confirmation time. `fee_amount`
  matches the original signed fee.
- `from_currency` is the billed currency. `to_currency` is the ledger and
  settlement currency. `rate` is positive exact decimal text in units of
  the ledger currency per unit billed. The importer multiplies the signed
  fee by this documented rate. It rejects evidence that requires guessing,
  inverting a rate, or rounding beyond the ledger's precision.

Use the original same-currency decimal strings for fees already billed in the
ledger currency.

## Generate private report metadata

Run `catalog` with `--root`, `--date`, `--revision`, and `--release`.
Redirect stdout to a mode-`0600` catalog in your private folder. The
catalog includes the complete class list from the verified frozen parent
board, the opening report reference and the original HTML digest. The class
list uses the reader board edition. Trade attribution still requires the
opening evidence and approval. Compare the original HTML at `reports/<date>.html`,
`reports/_evidence/<date>/<revision>/history/<date>.html`, or
`reports/_evidence/<date>/<revision>/reader-original.html` with that digest.
Use only the matching shell in the private preview.
