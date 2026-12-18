# Security

This project handles the shape of financial data, so a few rules are part of the design:

- No real company data is in this repository. All invoices, GSTINs and amounts are generated.
- API keys come from the environment (`ANTHROPIC_API_KEY`, or an `ant auth login` profile) and the payment
  signing key from `FINOPS_SIGNING_KEY`. Neither is ever written to disk by this code.
- The signing key must live only in the service that shows a person the batch and records their approval.
  The pipeline and any agent built on it should run without it.
- Invoice text is treated as data. The Claude extractor's system prompt says so, its output is constrained to
  a JSON schema, and every extracted value is re-checked by deterministic rules before anything is routed.

To report a vulnerability, open a private security advisory on GitHub rather than a public issue.
