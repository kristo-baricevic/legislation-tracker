# `legislation` app

## Purpose

This app is the **core “what is a bill?”** data model. It stores the official text and metadata for bills, deterministic evidence-backed summaries (**contracts**), and how bills relate to **topics** and each other (**similarity**). Think of it as the library catalog for legislation the system tracks.

## How it works (plain English + tech)

- **PostgreSQL** holds all tables; **Django ORM** defines models like `Bill`, `BillDocument`, `BillContract`, etc.
- A **Bill** is one measure (e.g. “HR 7898” in Congress 119): title, status, sponsor link, hashes for change detection, and processing state.
- **BillDocument** is a specific **version** of the bill text (introduced, engrossed, enrolled…), with a **source URL** (often from Congress.gov) and optional **S3** keys when files are stored. The `is_active_version` flag marks the “current” version for display.
- **BillContract** is the structured, plain-language interpretation of a document version (`contract_json`), with a hash so we know when the interpretation changed.
- **EvidenceSpan** ties contract fields back to **exact spans** in the source text (for transparency and citations).
- **Topic** / **BillTopic** support tagging bills for search and feeds.
- **Related bills** combines whole-bill overlap, indexed provision matches and official CRS relationships. The [matching guide](../../../docs/bill-matching/README.md) describes scoring and ranking.

The **Django REST Framework (DRF)** exposes read-only **list/detail APIs** for bills (`/api/bills/`) so the **Next.js** frontend can show tables and detail pages.

Downloaded versions use the configured document store. The [deterministic extractor](extraction/README.md) writes source-backed contracts and evidence. The [claim reader](../../../docs/bill-enhancement/README.md) publishes a separate enhancement after confirmation.

The public bill response is compact. A 2.1 contract exposes orientation and
counts there, while substantive arrays and evidence are available through
bounded contract endpoints:

- `/api/contracts/{id}/reader-items/`
- `/api/contracts/{id}/financial-items/`
- `/api/contracts/{id}/timeline-items/`
- `/api/contracts/{id}/definition-items/`
- `/api/contracts/{id}/evidence/` (requires exactly one reader item ID)

The bill's complete official summary is also loaded separately after explicit
reader action.

## What you’ll find here

| Model | Role |
|--------|------|
| `Bill` | Canonical bill metadata. |
| `BillDocument` | Per-version text/source metadata. |
| `BillContract` | Interpreted “contract” JSON per document. |
| `EvidenceSpan` | Links contract fields to source text. |
| `Topic`, `BillTopic` | Policy tags. |
| `BillMatch` | Each bill’s own ranked matches. Database constraints limit each source bill to slots 1–50. |
| `CRSBillLink` | Official evidence by reporting bill and Congress. Either bill can discover the other, even if the counterpart was ingested later. |

For a new installation, run `python manage.py migrate` and seed the official links with
`python manage.py import_crs_bill_links --congress 119 hr.zip s.zip` using that Congress’s
GovInfo BILLSTATUS archives. Regular bill relationship syncs update the reporting bill’s evidence from Congress.gov.
