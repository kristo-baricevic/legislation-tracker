# Deterministic NLP before enhancement

The extractor turns the stored text of one bill version into a **contract**: a versioned JSON analysis with claims, source spans and reader sections. Ingestion can produce this analysis without a provider key. The claim reader plans its own evidence batches from the bill source.

### From text to reader

1. `parse_federal_structure` locates sections and preserves their positions in the stored text. `legal_rules.extract_claims` identifies supported requirements, amendments, applicability, definitions and timing patterns. [Parse sections and claims](https://github.com/kristo-baricevic/legislation-tracker/blob/cab634cf2bdd7172c5ad85659585d4ce7b713b63/legislation-tracker-backend/apps/legislation/extraction/service.py#L35-L38)
2. Compose sets `LEGAL_NLP_V21_WRITE_ENABLED=True` for the `2.1-legal-nlp` writer. In this mode, `parse_operative_clauses` tracks who acts, what words such as “may” or “shall” permit or require, and which parent clause governs a leaf. For example, a requirement to **study whether** a payment should be made is a study requirement. Treating the embedded payment as an order to spend changes the law. [Parse operative clauses](https://github.com/kristo-baricevic/legislation-tracker/blob/cab634cf2bdd7172c5ad85659585d4ce7b713b63/legislation-tracker-backend/apps/legislation/extraction/service.py#L39-L43)
3. Financial rules extract recognized amounts and their governing clauses. Context enrichment and source coverage retain references and qualifying text. The renderer orders items by source position and associates the explanatory text with evidence. Character offsets refer to the stored source string. [Extract and enrich financial claims](https://github.com/kristo-baricevic/legislation-tracker/blob/cab634cf2bdd7172c5ad85659585d4ce7b713b63/legislation-tracker-backend/apps/legislation/extraction/service.py#L41-L49)
4. The generation task persists the contract and evidence. Expected rejections such as missing text or no supported claims, and contract-validation failures, return a legacy result with a reason. The metadata-only generation path separately handles bills awaiting a document. [Persist source spans](https://github.com/kristo-baricevic/legislation-tracker/blob/cab634cf2bdd7172c5ad85659585d4ce7b713b63/legislation-tracker-backend/apps/legislation/tasks.py#L517-L534) [Record the fallback reason](https://github.com/kristo-baricevic/legislation-tracker/blob/cab634cf2bdd7172c5ad85659585d4ce7b713b63/legislation-tracker-backend/apps/legislation/extraction/service.py#L71-L89)

### From source text to a cited rescission

Run this in a backend Django shell. The inputs have the same attributes the extractor reads from a bill and its document.

```python
from types import SimpleNamespace
from django.test import override_settings
from apps.legislation.extraction.service import extract_contract

source = "SEC. 2. SAVINGS\n$5,000,000 in unobligated balances is hereby rescinded.\n"
bill = SimpleNamespace(jurisdiction="federal", title="Savings Act", summary="")
document = SimpleNamespace(extracted_text=source, version_label="Introduced")
with override_settings(LEGAL_NLP_V21_WRITE_ENABLED=True):
    result = extract_contract(document=document, bill=bill)

assert result.fallback_reason is None
item = result.contract_json["financial_items"][0]
assert item["financial_action"] == "rescission"
span = next(e for e in result.evidence if "$5,000,000" in e.quoted_text)
assert source[span.start_char:span.end_char] == span.quoted_text
```

The financial item records a rescission. The offsets let the reader recover the exact supporting text from this document version. [extract_contract](https://github.com/kristo-baricevic/legislation-tracker/blob/75a671b1de700dfc3d47e5ea7e6a5643ec2e75a7/legislation-tracker-backend/apps/legislation/extraction/service.py#L27)

Topic tagging is a separate deterministic step. It scores taxonomy keywords against bill and contract text, applies stronger evidence requirements to longer text, and emits up to five matches by default. With no match it falls back to the general topic at zero confidence. These tags feed discovery and matching rather than serving as evidence for legal claims.

[Extractor entry point](https://github.com/kristo-baricevic/legislation-tracker/blob/75a671b1de700dfc3d47e5ea7e6a5643ec2e75a7/legislation-tracker-backend/apps/legislation/extraction/service.py#L27) · [Clause context](https://github.com/kristo-baricevic/legislation-tracker/blob/75a671b1de700dfc3d47e5ea7e6a5643ec2e75a7/legislation-tracker-backend/apps/legislation/extraction/operative_context.py#L125) · [Financial rules](https://github.com/kristo-baricevic/legislation-tracker/blob/75a671b1de700dfc3d47e5ea7e6a5643ec2e75a7/legislation-tracker-backend/apps/legislation/extraction/financial_rules.py#L568) · [Reader assembly](https://github.com/kristo-baricevic/legislation-tracker/blob/75a671b1de700dfc3d47e5ea7e6a5643ec2e75a7/legislation-tracker-backend/apps/legislation/extraction/reader_brief.py#L282) · [Persistence and topic tagging](https://github.com/kristo-baricevic/legislation-tracker/blob/75a671b1de700dfc3d47e5ea7e6a5643ec2e75a7/legislation-tracker-backend/apps/legislation/tasks.py#L839) · [Extraction tests](https://github.com/kristo-baricevic/legislation-tracker/blob/75a671b1de700dfc3d47e5ea7e6a5643ec2e75a7/legislation-tracker-backend/apps/legislation/tests/test_extraction_service.py#L53) · [Enhancement planning](../../../../docs/bill-enhancement/README.md)
