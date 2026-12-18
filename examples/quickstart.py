"""Process three invoices and print what the pipeline decided. Run: python examples/quickstart.py"""

from finops.extraction import RuleBasedExtractor
from finops.pipeline import APPipeline
from finops.synth import generate

ds = generate(12, seed=21)
pipe = APPipeline(ds.buyer.gstin, ds.vendors, ds.pos, ds.grns, RuleBasedExtractor(), ds.today)

for doc in ds.docs[:3]:
    out = pipe.process(doc.doc_id, doc.text)
    print(doc.text, "\n")
    print(f"decision: {out.result.decision}; approval chain: {' > '.join(out.result.approval_chain)}")
    for f in out.result.findings:
        print(f"  [{f.severity.value}] {f.type.value}: {f.message}")
    print("-" * 72)
