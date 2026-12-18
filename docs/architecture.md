# Architecture

## Flow

```
invoice text ─► Extractor ─► ExtractionResult
                               │  missing critical field? ──► on_hold (EXTRACTION_INCOMPLETE)
                               ▼
                    misread check (letter inside a number)          REVIEW
                    validate_invoice_fields (gst.py)                BLOCK / REVIEW
                    three_way_match (matching.py)                   BLOCK / REVIEW
                    DuplicateRegistry.check (duplicates.py)         BLOCK / REVIEW
                               │
             ┌─────────────────┼──────────────────────┐
         any BLOCK        only REVIEW              nothing
          on_hold         needs_review        ready_for_approval
       vendor draft      vendor draft +        base approval chain
                         longer chain          posting for Tally/ERP
```

Every finding carries a type (`ExceptionType`), a severity and the field it concerns. Severity is the
routing contract:

- **BLOCK**: the invoice cannot be paid as it stands. A wrong GSTIN, a quantity above what was received,
  an exact duplicate.
- **REVIEW**: a person must look, and may approve with a written reason. A price a little above the PO, an
  invoice older than 18 months, a suspected duplicate, a number that may have been misread.

## State the pipeline keeps

- `Ledger`: quantity already billed per PO line. Updated only for invoices that are not blocked, so a held
  invoice does not use up a receipt.
- `DuplicateRegistry`: every invoice seen that was not itself an exact duplicate.

Both are in memory in this reference implementation. In production they are tables with a unique
constraint on (supplier GSTIN, normalised invoice number, financial year) and on (PO, line).

## Extraction

`RuleBasedExtractor` reads labels, not positions, so it handles the common Indian label variants
("Bill No.", "Dated", "Buyer's Order No.", "GSTIN/UIN"). It repairs scanner errors only where the structure
proves the repair: a GSTIN position that must be a digit, an amount that must be numeric. It never changes
a GSTIN's check character, because guessing the check character until it verifies would turn a genuinely
wrong GSTIN into a different valid one. An early version did exactly that; the test
`test_clean_documents_extract_exactly` caught it.

`ClaudeExtractor` sends the text with a JSON schema (`output_config.format`), low effort, and server-side
fallback for refusals. Its output goes through the same checks. A refusal or truncated answer becomes
`EXTRACTION_INCOMPLETE`, never a guess.

## Approvals and payment

See [controls.md](controls.md) for each control, where it is enforced and which test proves it.
