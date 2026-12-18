# Benchmark method

`finops bench` generates labelled data, runs the full pipeline on every invoice in order, and compares the
result with the ground truth kept by the generator. Same seed, same data, same numbers (apart from timing).

## Data

- 14 vendors in 6 states around a buyer in Madhya Pradesh, so both intra-state (CGST + SGST) and
  inter-state (IGST) supplies occur.
- 16 catalogue items with HSN/SAC codes typical of an events and infrastructure company, at 5% or 18% GST.
- Each invoice comes from its own PO (1 to 3 lines) and GRN; 15% of POs are partly delivered and billed for
  what arrived.
- About 40% of invoices carry an e-invoice IRN.
- Layouts: a bordered table export, a vertical item-block layout, a Tally-style print, and a fourth
  "compact" layout used only for the unseen-layout run.
- Scanner noise: 20% of documents pass through `ocr_noise`, which on 6% of their lines swaps a digit for its
  letter look-alike (0→O, 1→I, 5→S, 8→B), adds spacing, or changes case.

## Planted defects

| Scenario | Share | Must raise |
|---|---|---|
| clean | 55% | nothing |
| price_variance | 5% | PRICE_VARIANCE |
| short_receipt | 5% | QTY_EXCEEDS_RECEIPT |
| duplicate_exact | 5% | DUPLICATE_EXACT |
| missing_grn | 4% | GRN_MISSING |
| duplicate_fuzzy | 4% | DUPLICATE_SUSPECTED |
| wrong_tax_head, bad_gstin, arithmetic_error, item_not_on_po | 3% each | the matching type |
| wrong_buyer_gstin, invalid_rate, future_date, bad_invoice_no, missing_po | 2% each | the matching type |

Some defects have honest side effects, such as a duplicate also exceeding the received quantity; those are
listed as `allowed` in `synth/generator.py` and not counted as false positives.

## Metrics

- **Processing time**: wall-clock per invoice for extract + validate + match + dedupe + route, with
  `time.perf_counter`.
- **Extraction field accuracy**: exact match of 12 header fields and 7 fields per line, positionally.
  Descriptions and names compare case-insensitively.
- **Exception rate**: share of invoices with any finding. **Straight-through**: share routed
  `ready_for_approval`.
- **Planted defects caught**: share of defective invoices where every required exception type was raised.
- **Defective invoices passed straight through**: the safety number. Must be 0.
- **Straight-through invoices with a misread key field**: invoices routed `ready_for_approval` whose
  extracted supplier GSTIN, invoice number, PO or total differs from the truth. Must be 0.
- **Cost per invoice**: (compute time × vCPU price + LLM tokens × list price + human minutes × hourly cost)
  ÷ invoices. Human minutes depend on the routing decision. All prices are in `CostAssumptions`.

## Running with Claude

```bash
pip install -e ".[llm]"
ant auth login            # or: export ANTHROPIC_API_KEY=...
finops bench --extractor claude --model claude-opus-5-5 --n 100 --unseen 50
```

This makes one API call per invoice and is billed. Token counts are taken from each response's `usage` and
priced with `LLM_PRICES_USD` in `bench.py`.
