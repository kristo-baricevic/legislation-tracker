"""Deterministic provider used only by the explicitly gated E2E settings."""

from __future__ import annotations

import time

from .base import CredentialCheck, ProviderCapabilities, ProviderResult, ProviderUsage


class E2EEnhancementProvider:
    provider_name = "e2e"
    capabilities = ProviderCapabilities(
        wire_api="none",
        schema_profile="e2e_deterministic",
        reasoning_mapping={},
        privacy_flags={},
        validation_profile="none",
        usage_shape="fixed",
        refusal_completion_profile="none",
        error_profile="none",
        unsupported_schema_keywords=frozenset(),
    )

    def validate_credential(
        self,
        *,
        api_key: str,
        requested_model: str,
        timeout_seconds: int,
    ) -> CredentialCheck:
        return CredentialCheck(valid=api_key.startswith("e2e-"))

    def enhance_bill(self, *, api_key: str, request, timeout_seconds: int):
        # Keep the real broker/worker/poll path observable in Playwright.
        time.sleep(0.5)
        env = getattr(request, "request_envelope", {})
        stage = env.get("claim_stage")
        packet = env.get("source_packet", {})
        text = "Rural hospitals would receive $100 in grants."
        if stage in {"extract", "repair"}:
            output = {
                "claims": [
                    {
                        "owner": key,
                        "evidence": [key],
                        "title": "Grants for rural hospitals",
                        "text": (
                            text
                            if "$100" in packet["evidence"][key]
                            else packet["evidence"][key]
                        ),
                        "money": (
                            {
                                "kind": "grant",
                                "value": "100",
                                "measure": "USD",
                                "comparator": "exact",
                                "benchmark": None,
                                "base": None,
                                "unit": None,
                                "period": None,
                                "recurrence": None,
                                "purpose": "grants",
                            }
                            if "$100" in packet["evidence"][key]
                            else None
                        ),
                        "actor": "the Secretary",
                        "recipient": "rural hospitals",
                        "modality": "required",
                        "conditions": [],
                        "exceptions": [],
                    }
                    for key in packet["owned"]
                ]
            }
        elif stage == "structure":
            output = {
                "decisions": [
                    {"owner": key, "role": "substantive", "implemented_by": []}
                    for key in packet["owned"]
                ]
            }
        elif stage == "audit":
            output = {
                "verdicts": [
                    {
                        "id": key,
                        "status": "supported",
                        "field": "",
                        "evidence": candidate["evidence"],
                    }
                    for key, candidate in packet["candidates"].items()
                ],
                "coverage": [
                    {"owner": key, "status": "complete"} for key in packet["owned"]
                ],
                "omitted": [],
            }
            if packet.get("coverage_version") == 2:
                del output["omitted"]
                for row in output["coverage"]:
                    row["explained_by"] = [
                        cid
                        for cid, c in {
                            **packet.get("active_explanations", {}),
                            **packet["candidates"],
                        }.items()
                        if row["owner"] in c["evidence"]
                    ]
                    row["remaining_rules"] = []
                    if packet.get("outstanding_rules"):
                        row["resolutions"] = [
                            {
                                "rule_id": rid,
                                "explanation_id": row["explained_by"][0],
                            }
                            for rid in packet["outstanding_rules"].get(row["owner"], {})
                            if row["explained_by"]
                        ]
        elif stage == "consolidate":
            output = {"duplicates": []}
        elif stage == "section_copy":
            output = {
                "edits": [
                    {"id": key, "text": candidate["text"]}
                    for key, candidate in packet["candidates"].items()
                ]
            }
        elif stage in {"summary_audit", "section_audit"}:
            output = {
                "verdicts": [
                    {
                        "id": key,
                        "status": "supported",
                        "field": "",
                        "evidence": candidate["evidence"],
                    }
                    for key, candidate in packet["candidates"].items()
                ],
                "omitted": [],
            }
        elif stage == "summary":
            output = {
                "sentences": [
                    {"text": text, "claim_ids": list(packet["claims"])}
                ]
            }
        else:
            raise ValueError(f"Unsupported E2E enhancement stage: {stage}")
        return ProviderResult(
            output, ProviderUsage(12, 8, 20), "e2e-reader-response", "e2e-model"
        )
