# Deterministic NLP before enhancement

The extractor turns the stored text of one bill version into a **contract**: a versioned JSON analysis with claims, source spans and reader sections. Ingestion can produce this analysis without a provider key. The claim reader plans its own evidence batches from the bill source.

### From text to reader

1. `parse_federal_structure` locates sections and preserves their positions in the stored text. `legal_rules.extract_claims` identifies supported requirements, amendments, applicability, definitions and timing patterns.
2. Compose sets `LEGAL_NLP_V21_WRITE_ENABLED=True` for the `2.1-legal-nlp` writer. In this mode, `parse_operative_clauses` tracks who acts, what words such as “may” or “shall” permit or require, and which parent clause governs a leaf. For example, a requirement to **study whether** a payment should be made is a study requirement. Treating the embedded payment as an order to spend changes the law.
3. Financial rules extract recognized amounts and their governing clauses. Context enrichment and source coverage retain references and qualifying text. The renderer orders items by source position and associates the explanatory text with evidence. Character offsets refer to the stored source string.
4. The generation task persists the contract and evidence. Expected rejections such as missing text or no supported claims, and contract-validation failures, return a legacy result with a reason. The metadata-only generation path separately handles bills awaiting a document.

Inspect the extractor directly in a Django shell with an existing `BillDocument` named `document`. This computes the result in memory:

```python
from apps.legislation.extraction.service import extract_contract

result = extract_contract(document=document, bill=document.bill)
print(result.schema_version, result.method, result.fallback_reason)
print(len(result.evidence), sorted(result.contract_json))
```

Topic tagging is a separate deterministic step. It scores taxonomy keywords against bill and contract text, applies stronger evidence requirements to longer text, and emits up to five matches by default. With no match it falls back to the general topic at zero confidence. These tags feed discovery and matching rather than serving as evidence for legal claims.

[Extractor entry point](service.py) · [Clause context](operative_context.py) · [Financial rules](financial_rules.py) · [Reader assembly](reader_brief.py) · [Persistence and topic tagging](../tasks.py) · [Extraction tests](../tests/test_extraction_service.py) · [Enhancement planning](../../../../docs/bill-enhancement/README.md)
