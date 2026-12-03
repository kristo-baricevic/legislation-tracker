"""Offline extractor evaluation and replay of saved provider artifacts."""

import json
import math
from pathlib import Path
from time import perf_counter
from types import SimpleNamespace

from django.core.management.base import BaseCommand, CommandError
from django.test import override_settings
from jsonschema import ValidationError

from apps.legislation.enhancements.schema import validate_enhancement_output
from apps.legislation.evaluation.reader_quality import ai_items, nlp_items, score_reader
from apps.legislation.extraction.service import extract_contract

CORPUS_DIR = Path(__file__).resolve().parents[2] / "tests/fixtures/reader_evals"


class Command(BaseCommand):
    help = "Evaluate real NLP output or replay AI artifacts without network calls or database writes."
    requires_system_checks = []

    def add_arguments(self, parser):
        parser.add_argument("--case", action="append", dest="cases")
        parser.add_argument(
            "--suite",
            choices=["correctness", "whole-bill", "claim-verification"],
            help="Select the bounded correctness corpus",
        )
        parser.add_argument(
            "--replay", help="JSON artifact from evaluate_bill_enhancements"
        )
        parser.add_argument(
            "--output", help="Write JSON metrics before returning a failing exit status"
        )
        parser.add_argument("--input-usd-per-million", type=float)
        parser.add_argument("--output-usd-per-million", type=float)
        parser.add_argument(
            "--max-item-words",
            type=int,
            help="Fail the release gate if any displayed item exceeds this word limit",
        )

    def handle(self, *args, **options):
        if options["suite"] == "claim-verification":
            from apps.legislation.evaluation.claim_gate import paired_gate

            replay = (
                json.loads(Path(options["replay"]).read_text())
                if options["replay"]
                else {}
            )
            report = paired_gate(replay)
            if options["output"]:
                Path(options["output"]).write_text(json.dumps(report, indent=2) + "\n")
            for row in report["results"]:
                self.stdout.write(
                    f"{row['bill']}: " + ("; ".join(row["reasons"]) or "pass")
                )
            if not report["passed"]:
                raise CommandError("Claim-verification release gate not met.")
            return
        if options["suite"] == "whole-bill":
            from apps.legislation.evaluation.whole_bill import (
                markdown_report,
                run_benchmark,
            )

            if not options["output"]:
                raise CommandError(
                    "Whole-bill review requires --output for its review packet."
                )
            if Path(options["output"]).suffix != ".json":
                raise CommandError(
                    "Whole-bill --output must end in .json; the companion Markdown report is separate."
                )
            if any(
                options[name] is not None
                for name in (
                    "max_item_words",
                    "input_usd_per_million",
                    "output_usd_per_million",
                )
            ):
                raise CommandError(
                    "Whole-bill review reports readability separately and does not accept price or word-limit gates."
                )
            try:
                report = run_benchmark(
                    replay_path=options["replay"], selected=options["cases"]
                )
                path = Path(options["output"])
                path.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n")
                path.with_suffix(".md").write_text(markdown_report(report))
            except (OSError, ValueError, KeyError, TypeError) as exc:
                raise CommandError(f"Whole-bill benchmark failed: {exc}") from exc
            for case in report["results"]:
                for pipeline, result in case["pipelines"].items():
                    self.stdout.write(
                        f"{case['case_id']} {pipeline}: {result['status']}; gate={result['release_gate']}; items={len(result['output_items'])}; mechanical_failures={len(result['mechanical_failures'])}"
                    )
            raise CommandError(
                f"Whole-bill gate {report['release_gate']}: provisional keys and human review pending. Reports saved to {path} and {path.with_suffix('.md')}."
            )
        if options["max_item_words"] is not None and options["max_item_words"] <= 0:
            raise CommandError("--max-item-words must be positive")
        cases = {
            case["id"]: case
            for path in sorted(CORPUS_DIR.glob("*.json"))
            if (case := json.loads(path.read_text()))
        }
        chosen = options["cases"] or list(cases)
        if set(chosen) - cases.keys():
            raise CommandError("Unknown evaluation case.")
        if options["suite"]:
            chosen = [
                c for c in chosen if options["suite"] in cases[c].get("suites", [])
            ]
        if not chosen:
            raise CommandError("No evaluation cases selected.")
        rates = None
        price = [options["input_usd_per_million"], options["output_usd_per_million"]]
        if any(p is not None for p in price):
            if not all(p is not None and math.isfinite(p) and p >= 0 for p in price):
                raise CommandError(
                    "Provide both finite, nonnegative per-million prices."
                )
            rates = dict(
                zip(("input_per_million", "output_per_million"), price, strict=True)
            )
        replay = None
        if options["replay"]:
            try:
                rows = json.loads(Path(options["replay"]).read_text())["results"]
                replay = {row["case_id"]: row for row in rows}
                if len(rows) != len(replay):
                    raise ValueError("Duplicate case IDs")
            except (OSError, ValueError, KeyError, TypeError) as exc:
                raise CommandError("Invalid replay artifact") from exc
        results = []
        for case_id in chosen:
            case = cases[case_id]
            start = perf_counter()
            if replay is not None:
                row = replay.get(case_id, {})
                output = row.get("output", {})
                schema_valid = True
                try:
                    validate_enhancement_output(output, row.get("source_snapshot", []))
                except (ValidationError, TypeError, KeyError):
                    schema_valid = False
                if not isinstance(output, dict) or not schema_valid:
                    output = {}
                quality = score_reader(
                    {**case, "truncated": row.get("truncated", False)},
                    ai_items(output),
                    sources=row.get("source_snapshot", []),
                    usage=row.get("usage"),
                    rates=rates,
                    elapsed_ms=row.get("latency_ms"),
                    pipeline="ai",
                )
                if not output or row.get("status") == "failed":
                    quality["passed"] = False
                    quality["failures"].append("missing_or_failed_output")
                    quality["dimensions"]["correctness"]["status"] = "fail"
                quality["metrics"]["schema_valid"] = schema_valid
                if output.get("claim_contract") == "claims-1":
                    inventory = output["claim_inventory"]
                    gaps = set(inventory["gaps"])
                    checked = set(inventory["checked"])
                    quality["metrics"]["claim_verification"] = {
                        "verified_claims": len(inventory["accepted"]),
                        "unresolved_source_units": len(gaps),
                        "total_source_units": len(gaps | checked),
                        "scope": "coverage receipts, not a semantic accuracy score",
                        "human_semantic_review": "unevaluated",
                        "calls": row.get("calls"),
                        "cache_hits": row.get("cache_hits"),
                    }
            else:
                with override_settings(LEGAL_NLP_V21_WRITE_ENABLED=True):
                    result = extract_contract(
                        bill=SimpleNamespace(
                            title=case["title"], jurisdiction="federal"
                        ),
                        document=SimpleNamespace(
                            extracted_text=case["text"],
                            version_label=case["source_version"],
                        ),
                    )
                quality = score_reader(
                    case,
                    nlp_items(
                        result.contract_json,
                        evidence=result.evidence,
                        source_text=case["text"],
                    ),
                    pipeline="nlp",
                    elapsed_ms=round((perf_counter() - start) * 1000, 2),
                )
                exact = all(
                    case["text"][e.start_char : e.end_char] == e.quoted_text
                    for e in result.evidence
                )
                quality["metrics"]["exact_evidence_offsets"] = exact
                if not exact or result.fallback_reason:
                    quality["passed"] = False
                    quality["failures"].append("extraction_or_evidence_failure")
                    quality["dimensions"]["correctness"]["status"] = "fail"
            if (
                options["max_item_words"]
                and quality["metrics"]["max_item_words"] > options["max_item_words"]
            ):
                quality["passed"] = False
                quality["failures"].append("readability_word_limit")
                quality["dimensions"]["readability"]["status"] = "fail"
            results.append({"case_id": case_id, "quality": quality})
            self.stdout.write(
                f"{case_id}: {'PASS' if quality['passed'] else 'FAIL'}; failures={quality['failures']}; missing={quality['missing_facts'] + quality['correctness']['missing_fact_ids']}; fragments={quality['metrics']['fragment_count']}; long_items={quality['metrics']['items_over_60_words']}"
            )
        artifact = {
            "corpus_version": "reader-2",
            "evaluator_version": "reader-correctness-2",
            "suite": options["suite"],
            "mode": "ai-replay" if replay is not None else "nlp",
            "cost_rates": rates,
            "results": results,
        }
        if options["output"]:
            Path(options["output"]).write_text(json.dumps(artifact, indent=2) + "\n")
        if any(not row["quality"]["passed"] for row in results):
            raise CommandError(
                "Reader quality evaluation failed; inspect the recorded failures."
            )
