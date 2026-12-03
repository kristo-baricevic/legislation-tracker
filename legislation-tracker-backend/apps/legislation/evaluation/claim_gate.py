"""Paired human adjudication on pinned whole bills; never infer correctness from keywords."""

import re
import math
from collections import Counter
from hashlib import sha256

from .whole_bill import ROOT

HOLDOUTS = ("BILLS-118hr7024eh", "BILLS-118hr4366enr", "BILLS-117hr8404enr")


def paired_gate(replay):
    from apps.legislation.enhancements.financial_claims import fingerprint

    reports = []
    for name in HOLDOUTS:
        text = (ROOT / "sources" / f"{name}.txt").read_bytes()
        answer = (ROOT / "answers" / f"{name}.md").read_bytes()
        hashes = {
            "text_sha256": sha256(text).hexdigest(),
            "answer_sha256": sha256(answer).hexdigest(),
        }
        case = replay.get(name, {})
        reasons = []
        expected_keys = set(
            re.findall(r"^(?:### )?([A-Z][A-Z0-9-]*) [—–]", answer.decode(), re.M)
        )
        sides = {}
        for version in ("baseline", "candidate"):
            run = case.get(version, {})
            review = run.get("human_review", {})
            stats = {
                "calls": run.get("calls"),
                "usage": run.get("usage"),
                "cost_usd": run.get("cost_usd"),
                "cache_hits": run.get("cache_hits"),
            }
            sides[version] = stats
            if (
                not run.get("public_result")
                or any(run.get(k) != v for k, v in hashes.items())
                or not review.get("reviewer")
                or review.get("result_sha256") != fingerprint(run["public_result"])
            ):
                reasons.append(
                    f"{version}: missing pinned, independently reviewed output"
                )
                continue
            rows = review.get("obligations", [])
            usage = run.get("usage")
            if (
                not isinstance(usage, dict)
                or any(
                    type(usage.get(k)) is not int or usage[k] < 0
                    for k in ("input_tokens", "output_tokens")
                )
                or any(
                    type(run.get(k)) is not int or run[k] < 0
                    for k in ("calls", "cache_hits")
                )
                or type(run.get("cost_usd")) not in (int, float)
                or not math.isfinite(run["cost_usd"])
                or run["cost_usd"] < 0
            ):
                reasons.append(f"{version}: incomplete cost or reuse measurements")
            statuses = {"verified", "source_fallback", "missing", "critical_error"}
            if (
                not rows
                or not all(
                    isinstance(r, dict)
                    and r.get("key")
                    and r.get("outcome") in statuses
                    for r in rows
                )
                or len({r["key"] for r in rows}) != len(rows)
                or not expected_keys
                or {r["key"] for r in rows} != expected_keys
            ):
                reasons.append(f"{version}: incomplete obligation labels")
                continue
            counts = Counter(r["outcome"] for r in rows)
            stats.update(
                obligations=len(rows),
                verified=counts["verified"],
                unresolved=counts["source_fallback"],
                missing=counts["missing"],
                critical_errors=counts["critical_error"],
                answers_to_reader_questions=review.get("reader_answers"),
                valid_paraphrases_rejected=review.get("valid_paraphrases_rejected"),
            )
            if version == "candidate":
                if (
                    counts["critical_error"]
                    or counts["missing"]
                    or not counts["verified"]
                ):
                    reasons.append("candidate: wrong, omitted or no verified facts")
                if (
                    run.get("content_caused_job_failures") != 0
                    or run.get("repeated_paid_siblings") != 0
                ):
                    reasons.append(
                        "candidate: delivery or reuse check failed or unmeasured"
                    )
                if review.get("reader_answers") != {
                    "purpose": True,
                    "affected": True,
                    "money": True,
                }:
                    reasons.append("candidate: reader questions failed or unreviewed")
        if all("verified" in s for s in sides.values()):
            a, b = sides["baseline"], sides["candidate"]
            if b["verified"] < a["verified"]:
                reasons.append("coverage regression or different denominators")
            if (
                not all(
                    type(s.get("valid_paraphrases_rejected")) is int
                    and s["valid_paraphrases_rejected"] >= 0
                    for s in sides.values()
                )
                or b["valid_paraphrases_rejected"] > a["valid_paraphrases_rejected"]
            ):
                reasons.append("paraphrase rejection regressed or unmeasured")
        if (
            b"PARTIAL SOURCE REVIEW" in answer
            or case.get("answer_key_accepted") is not True
        ):
            reasons.append("whole-bill answer key not independently complete")
        reports.append({"bill": name, **hashes, "pipelines": sides, "reasons": reasons})
    return {
        "suite": "claim-verification",
        "results": reports,
        "passed": not any(r["reasons"] for r in reports),
    }
