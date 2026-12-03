from django.contrib.postgres.indexes import GinIndex
from django.contrib.postgres.search import SearchVectorField
from django.db import models


class ProcessingStatus(models.TextChoices):
    PENDING = "pending", "Pending"
    PROCESSING = "processing", "Processing"
    COMPLETE = "complete", "Complete"
    FAILED = "failed", "Failed"


class Topic(models.Model):
    """Policy area or subject for tagging bills (e.g. climate, health care)."""

    name = models.CharField(max_length=255)
    slug = models.SlugField(max_length=100, unique=True, db_index=True)
    description = models.TextField(null=True, blank=True)

    class Meta:
        db_table = "legislation_topic"

    def __str__(self):
        return self.name


class Bill(models.Model):
    """
    Canonical metadata for a single bill. No interpretation stored here.
    latest_contract is denormalized for performance (set in a later migration).
    """

    jurisdiction = models.CharField(max_length=20)  # federal, state
    session = models.IntegerField(db_index=True)  # e.g. 119
    bill_number = models.CharField(max_length=50, db_index=True)  # e.g. HR 1234
    title = models.TextField()
    summary = models.TextField(null=True, blank=True)
    summary_source = models.CharField(max_length=32, blank=True, default="")
    summary_action_date = models.DateField(blank=True, null=True)
    summary_version_code = models.CharField(max_length=16, blank=True, default="")
    summary_last_updated_at = models.DateTimeField(blank=True, null=True)
    # Congress.gov supplies a complete latest-action sentence, not a short enum.
    status = models.TextField()
    passage_actions = models.JSONField(default=list, blank=True)
    processing_status = models.CharField(
        max_length=20,
        choices=ProcessingStatus.choices,
        default=ProcessingStatus.PENDING,
        db_index=True,
    )
    introduced_at = models.DateField(null=True, blank=True)
    last_action_at = models.DateTimeField(null=True, blank=True)
    sponsor = models.ForeignKey(
        "congress.Representative",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="sponsored_bills",
    )
    latest_contract = models.ForeignKey(
        "legislation.BillContract",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
    )
    source_api_id = models.CharField(max_length=255, null=True, blank=True)
    metadata_hash = models.CharField(
        max_length=64, null=True, blank=True, db_index=True
    )
    last_activity_at = models.DateTimeField(null=True, blank=True, db_index=True)
    last_activity_sequence = models.BigIntegerField(
        null=True, blank=True, db_index=True
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "legislation_bill"
        constraints = [
            models.UniqueConstraint(
                fields=["session", "bill_number"],
                name="legislation_bill_session_number_uniq",
            )
        ]
        indexes = [
            models.Index(fields=["-updated_at"]),
            models.Index(fields=["processing_status"]),
        ]

    def __str__(self):
        return f"{self.bill_number} ({self.session})"


class BillDocument(models.Model):
    """Original document version (PDF/XML). One per bill per version_label."""

    bill = models.ForeignKey(
        Bill,
        on_delete=models.CASCADE,
        related_name="documents",
    )
    version_label = models.CharField(
        max_length=50
    )  # introduced, amended, engrossed, enrolled
    # Position in the official text-version list. This is source chronology,
    # intentionally distinct from the asynchronous download completion time.
    source_order = models.PositiveIntegerField(null=True, blank=True)
    is_active_version = models.BooleanField(default=False, db_index=True)
    object_storage_key = models.CharField(max_length=512, null=True, blank=True)
    content_type = models.CharField(max_length=128, null=True, blank=True)
    file_size_bytes = models.PositiveIntegerField(null=True, blank=True)
    source_url = models.URLField(max_length=1024, null=True, blank=True)
    raw_text = models.TextField(null=True, blank=True)
    extracted_text = models.TextField(null=True, blank=True)
    # Database-maintained so bulk updates cannot leave lookup hashes stale.
    reader_text_hash = models.GeneratedField(
        expression=models.functions.SHA256(
            models.functions.Coalesce(
                models.functions.NullIf("extracted_text", models.Value("")),
                "raw_text",
                models.Value(""),
                output_field=models.TextField(),
            )
        ),
        output_field=models.CharField(max_length=64),
        db_persist=True,
    )
    stored_text_summary = models.TextField(null=True, editable=False)
    summary_text_hash = models.CharField(
        max_length=64, blank=True, default="", editable=False
    )

    def save(self, *args, **kwargs):
        import hashlib

        from .source_summary import document_summary

        fields = kwargs.get("update_fields")
        if fields is None or {"extracted_text", "raw_text"}.intersection(fields):
            # With a partial write the other field may have changed in memory.
            text_fields = ("extracted_text", "raw_text")
            values = {key: getattr(self, key) for key in text_fields}
            if fields and self.pk:
                missing = [key for key in text_fields if key not in fields]
                if missing:
                    values.update(
                        type(self).objects.filter(pk=self.pk).values(*missing).get()
                    )
            text = values["extracted_text"] or values["raw_text"] or ""
            digest = hashlib.sha256(text.encode()).hexdigest()
            if self.summary_text_hash != digest:
                self.stored_text_summary = document_summary(text)
                self.summary_text_hash = digest
            if fields:
                kwargs["update_fields"] = set(fields) | {
                    "stored_text_summary",
                    "summary_text_hash",
                }
        super().save(*args, **kwargs)

    # Exact version-specific official purpose from the original document form.
    # Kept separate so existing text offsets and source hashes never shift.
    source_purpose = models.TextField(blank=True, default="")
    content_hash = models.CharField(max_length=64, null=True, blank=True, db_index=True)
    downloaded_at = models.DateTimeField(null=True, blank=True)
    parsed_at = models.DateTimeField(null=True, blank=True)
    contract_generated_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "legislation_billdocument"
        constraints = [
            models.UniqueConstraint(
                fields=["bill", "version_label"],
                name="legislation_billdocument_bill_version_uniq",
            )
        ]
        indexes = [
            models.Index(fields=["bill"]),
            models.Index(fields=["version_label"]),
            models.Index(fields=["bill", "is_active_version"]),
        ]

    def __str__(self):
        return f"{self.bill_id} / {self.version_label}"


class BillContract(models.Model):
    """Structured interpretation of a bill version (plain-language contract)."""

    bill = models.ForeignKey(
        Bill,
        on_delete=models.CASCADE,
        related_name="contracts",
    )
    document = models.ForeignKey(
        BillDocument,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="contracts",
    )
    schema_version = models.CharField(max_length=20, default="1.0")
    contract_json = models.JSONField(default=dict)
    reader_copy = models.JSONField(default=dict, blank=True)
    contract_hash = models.CharField(max_length=64, db_index=True)
    computed_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "legislation_billcontract"
        constraints = [
            models.UniqueConstraint(
                fields=["document", "contract_hash"],
                condition=models.Q(document__isnull=False),
                name="legislation_contract_document_hash_uniq",
            ),
            models.UniqueConstraint(
                fields=["bill", "contract_hash"],
                condition=models.Q(document__isnull=True),
                name="legislation_metadata_contract_hash_uniq",
            ),
        ]
        indexes = [
            models.Index(fields=["bill"]),
            models.Index(fields=["contract_hash"]),
            models.Index(fields=["bill", "-computed_at"]),
        ]

    def __str__(self):
        return f"Contract for Bill {self.bill_id} doc {self.document_id}"


class BillSearchChunk(models.Model):
    """Bounded, rebuildable public-search projection for one bill source."""

    class Kind(models.TextChoices):
        METADATA = "metadata", "Metadata"
        CONTRACT = "contract", "Contract"
        DOCUMENT = "document", "Document"

    bill = models.ForeignKey(
        Bill,
        on_delete=models.CASCADE,
        related_name="search_chunks",
    )
    document = models.ForeignKey(
        BillDocument,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="search_chunks",
    )
    contract = models.ForeignKey(
        BillContract,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="search_chunks",
    )
    kind = models.CharField(max_length=16, choices=Kind.choices)
    source_key = models.CharField(max_length=255)
    ordinal = models.PositiveIntegerField(default=0)
    text = models.TextField()
    search_vector = SearchVectorField(null=True, editable=False)
    source_hash = models.CharField(max_length=64)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "legislation_billsearchchunk"
        constraints = [
            models.UniqueConstraint(
                fields=["bill", "kind", "source_key", "ordinal"],
                name="legislation_search_chunk_source_uniq",
            )
        ]
        indexes = [
            models.Index(fields=["bill", "kind"], name="leg_search_bill_kind_idx"),
            models.Index(
                fields=["bill", "source_hash"], name="leg_search_bill_hash_idx"
            ),
            GinIndex(fields=["search_vector"], name="legislation_search_vector_gin"),
        ]


class EvidenceSpan(models.Model):
    """Maps a contract field back to exact source text (auditability)."""

    bill = models.ForeignKey(
        Bill,
        on_delete=models.CASCADE,
        related_name="evidence_spans",
    )
    document = models.ForeignKey(
        BillDocument,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="evidence_spans",
    )
    contract = models.ForeignKey(
        BillContract,
        on_delete=models.CASCADE,
        related_name="evidence_spans",
    )
    field_path = models.CharField(max_length=255)  # e.g. funding_allocations[0].amount
    start_char = models.PositiveIntegerField()
    end_char = models.PositiveIntegerField()
    quoted_text = models.TextField()
    page_number = models.PositiveIntegerField(null=True, blank=True)

    class Meta:
        db_table = "legislation_evidencespan"
        indexes = [
            models.Index(fields=["contract"]),
            models.Index(fields=["bill"]),
        ]


class BillEnhancement(models.Model):
    """Shared bill analysis with private payer attribution and attempt history."""

    class Status(models.TextChoices):
        PENDING = "pending", "Pending"
        RUNNING = "running", "Running"
        SUCCEEDED = "succeeded", "Succeeded"
        FAILED = "failed", "Failed"
        REFUSED = "refused", "Refused"
        OUTCOME_UNKNOWN = "outcome_unknown", "Outcome unknown"
        PAUSED = "paused", "Paused"

    user = models.ForeignKey(
        "accounts.User",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="bill_enhancements",
    )
    bill = models.ForeignKey(
        Bill,
        on_delete=models.CASCADE,
        related_name="private_enhancements",
    )
    provider = models.CharField(max_length=32)
    requested_model = models.CharField(max_length=128)
    reasoning_effort = models.CharField(max_length=16)
    prompt_version = models.CharField(max_length=32)
    output_schema_version = models.CharField(max_length=32)
    source_packet_version = models.CharField(max_length=32)
    source_fingerprint = models.CharField(max_length=64)
    request_fingerprint = models.CharField(max_length=64)
    source_manifest_json = models.JSONField(default=dict)
    source_snapshot_json = models.JSONField(default=list)
    status = models.CharField(
        max_length=24,
        choices=Status.choices,
        default=Status.PENDING,
        db_index=True,
    )
    result_json = models.JSONField(null=True, blank=True)
    validation_digest = models.GeneratedField(
        expression=models.functions.SHA256(
            models.functions.Concat(
                models.functions.SHA256(
                    models.functions.Coalesce(
                        models.functions.Cast("result_json", models.TextField()),
                        models.Value(""),
                        output_field=models.TextField(),
                    )
                ),
                models.functions.SHA256(
                    models.functions.Cast("source_snapshot_json", models.TextField())
                ),
            )
        ),
        output_field=models.CharField(max_length=64),
        db_persist=True,
    )
    rerun_after = models.PositiveBigIntegerField(null=True, blank=True)
    successful_attempt = models.OneToOneField(
        "BillEnhancementAttempt",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="promoted_enhancement",
    )
    published_attempt = models.OneToOneField(
        "BillEnhancementAttempt",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="published_enhancement",
    )
    result_completeness = models.CharField(max_length=16, default="none")
    input_tokens = models.PositiveBigIntegerField(null=True, blank=True)
    output_tokens = models.PositiveBigIntegerField(null=True, blank=True)
    total_tokens = models.PositiveBigIntegerField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    completed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "legislation_billenhancement"
        constraints = [
            models.UniqueConstraint(
                fields=["user", "bill", "request_fingerprint"],
                condition=models.Q(rerun_after__isnull=True),
                name="legislation_enhancement_request_uniq",
            ),
            models.UniqueConstraint(
                fields=["bill", "rerun_after"],
                name="legislation_bill_rerun_uniq",
            ),
        ]
        indexes = [
            models.Index(fields=["user", "bill", "-created_at"]),
            models.Index(
                fields=["bill", "status", "-created_at", "-id"],
                name="enh_bill_status_recent",
            ),
            models.Index(fields=["bill", "request_fingerprint"]),
        ]


class BillEnhancementAttempt(models.Model):
    """Append-only paid-action authorization and durable work item."""

    class Status(models.TextChoices):
        PENDING = "pending", "Pending"
        RUNNING = "running", "Running"
        SUCCEEDED = "succeeded", "Succeeded"
        FAILED = "failed", "Failed"
        REFUSED = "refused", "Refused"
        OUTCOME_UNKNOWN = "outcome_unknown", "Outcome unknown"
        PAUSED = "paused", "Paused"

    enhancement = models.ForeignKey(
        BillEnhancement,
        on_delete=models.CASCADE,
        related_name="attempts",
    )
    sequence = models.PositiveIntegerField()
    credential = models.ForeignKey(
        "accounts.LLMCredential",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="enhancement_attempts",
    )
    credential_revision = models.PositiveIntegerField()
    approved_request_fingerprint = models.CharField(
        max_length=64, default="", blank=True
    )
    execution_config = models.JSONField(default=dict, blank=True)
    reused_result_json = models.JSONField(null=True, blank=True)
    status = models.CharField(
        max_length=24,
        choices=Status.choices,
        default=Status.PENDING,
    )
    available_at = models.DateTimeField()
    dispatch_token = models.CharField(max_length=64, blank=True, default="")
    dispatch_lease_expires_at = models.DateTimeField(null=True, blank=True)
    run_token = models.CharField(max_length=64, blank=True, default="")
    lease_expires_at = models.DateTimeField(null=True, blank=True)
    estimated_input_tokens = models.PositiveBigIntegerField()
    input_tokens = models.PositiveBigIntegerField(null=True, blank=True)
    output_tokens = models.PositiveBigIntegerField(null=True, blank=True)
    total_tokens = models.PositiveBigIntegerField(null=True, blank=True)
    provider_response_id = models.CharField(max_length=255, blank=True, default="")
    resolved_model = models.CharField(max_length=128, blank=True, default="")
    pinned_model = models.CharField(max_length=255, blank=True, default="")
    result_json = models.JSONField(null=True, blank=True)
    failure_category = models.CharField(max_length=64, blank=True, default="")
    failure_detail = models.JSONField(default=dict, blank=True)
    citation_resolution_json = models.JSONField(default=dict, blank=True)
    started_at = models.DateTimeField(null=True, blank=True)
    completed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "legislation_billenhancementattempt"
        constraints = [
            models.UniqueConstraint(
                fields=["enhancement", "sequence"],
                name="legislation_enhancement_attempt_sequence_uniq",
            ),
            models.UniqueConstraint(
                fields=["enhancement"],
                condition=models.Q(status__in=["pending", "running"]),
                name="legislation_enhancement_one_active_attempt",
            ),
        ]
        indexes = [
            models.Index(fields=["status", "available_at"]),
            models.Index(fields=["status", "dispatch_lease_expires_at"]),
            models.Index(fields=["status", "lease_expires_at"]),
            models.Index(fields=["enhancement", "created_at"]),
        ]


class BillEnhancementWorkUnit(models.Model):
    """Durable reader plan; a split replaces its parent, not completed siblings."""

    attempt = models.ForeignKey(
        BillEnhancementAttempt, on_delete=models.CASCADE, related_name="work_units"
    )
    node_key = models.CharField(max_length=255)
    parent_key = models.CharField(max_length=255, blank=True, default="")
    batch_index = models.PositiveIntegerField()
    request_json = models.JSONField()
    status = models.CharField(max_length=16, default="pending")
    result_json = models.JSONField(null=True)
    reason = models.CharField(max_length=100, blank=True, default="")

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["attempt", "node_key"], name="enhancement_work_node_uniq"
            )
        ]


class BillProcessingCache(models.Model):
    """Versioned, content-addressed deterministic work; no credentials."""

    fingerprint = models.CharField(max_length=64, primary_key=True)
    kind = models.CharField(max_length=24)
    result_json = models.JSONField()
    created_at = models.DateTimeField(auto_now_add=True)


class BillEnhancementDiagnostic(models.Model):
    """Private transport evidence, deleted with its owner or after expiry."""

    owner = models.ForeignKey("accounts.User", on_delete=models.CASCADE)
    step = models.OneToOneField("BillEnhancementStep", on_delete=models.CASCADE)
    expires_at = models.DateTimeField(db_index=True)
    payload = models.JSONField()


class BillEnhancementCallCache(models.Model):
    """Shared call reservation and validated response, independent of user lifetime.

    Dispatching reservations are deliberately never expired into paid retries:
    a crashed caller may have already incurred provider charges.
    """

    fingerprint = models.CharField(max_length=64, primary_key=True)
    dispatch_identity = models.CharField(
        max_length=64, db_index=True, blank=True, default=""
    )
    status = models.CharField(max_length=24, default="dispatching")
    result_json = models.JSONField(null=True)
    response_id = models.CharField(max_length=255, default="", blank=True)
    resolved_model = models.CharField(max_length=255, default="", blank=True)
    diagnostic_code = models.CharField(max_length=100, default="", blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)


class BillEnhancementStep(models.Model):
    """Durable per-call authorization; dispatching after a crash is ambiguous."""

    attempt = models.ForeignKey(
        BillEnhancementAttempt, on_delete=models.CASCADE, related_name="steps"
    )
    step_index = models.PositiveIntegerField()
    stage = models.CharField(max_length=16)
    request_fingerprint = models.CharField(max_length=64)
    unit_ids = models.JSONField(default=list)
    status = models.CharField(max_length=24, default="prepared")
    response_id = models.CharField(max_length=255, default="", blank=True)
    result_json = models.JSONField(null=True)
    diagnostics = models.JSONField(default=dict)
    input_tokens = models.PositiveIntegerField(null=True)
    output_tokens = models.PositiveIntegerField(null=True)
    total_tokens = models.PositiveIntegerField(null=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["attempt", "step_index"], name="enhancement_step_index_uniq"
            )
        ]


class BillTopic(models.Model):
    """Many-to-many: bill tagged with topic (optional confidence)."""

    bill = models.ForeignKey(
        Bill,
        on_delete=models.CASCADE,
        related_name="bill_topics",
    )
    topic = models.ForeignKey(
        Topic,
        on_delete=models.CASCADE,
        related_name="bill_topics",
    )
    confidence_score = models.FloatField(null=True, blank=True)

    class Meta:
        db_table = "legislation_billtopic"
        constraints = [
            models.UniqueConstraint(
                fields=["bill", "topic"],
                name="legislation_billtopic_bill_topic_uniq",
            )
        ]
        indexes = [
            models.Index(fields=["topic"]),
            models.Index(fields=["bill"]),
            models.Index(fields=["topic", "bill"]),
        ]


class BillSimilarityState(models.Model):
    """Reusable features and an atomic, keyset-paginated comparison checkpoint."""

    bill = models.OneToOneField(
        Bill,
        on_delete=models.CASCADE,
        primary_key=True,
        related_name="similarity_state",
    )
    fingerprint = models.CharField(max_length=64)
    features = models.JSONField(default=dict)
    cursor = models.BigIntegerField(default=0)
    completed_fingerprint = models.CharField(max_length=64, default="")
    pending_matches = models.JSONField(default=list)


class BillProvisionMatches(models.Model):
    document = models.OneToOneField(BillDocument,on_delete=models.CASCADE,primary_key=True)
    source_hash = models.CharField(max_length=64)
    matches = models.JSONField(default=list)


class ProvisionIndexRevision(models.Model):
    session = models.IntegerField(primary_key=True)
    fingerprint = models.CharField(max_length=64,default="")


class CRSBillReporter(models.Model):
    """A recorded snapshot can have zero links after a correction."""

    recorded = models.BooleanField(default=False)

    session = models.IntegerField()
    reporter = models.CharField(max_length=50)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["session", "reporter"], name="unique_crs_reporter")
        ]


class CRSBillLink(models.Model):
    """One reporting bill's evidence. The other bill may not be ingested yet."""

    session = models.IntegerField()
    reporter = models.CharField(max_length=50)
    counterpart = models.CharField(max_length=50)
    kind = models.CharField(
        max_length=10, choices=[("identical", "Identical"), ("related", "Related")]
    )

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["session", "reporter", "counterpart"],
                name="unique_crs_bill_report",
            )
        ]
        indexes = [
            models.Index(
                fields=["session", "counterpart"], name="crs_counterpart_lookup"
            )
        ]


class BillMatch(models.Model):
    """One bill's independently ranked shortlist. Slots enforce the storage cap."""

    source = models.ForeignKey(
        Bill, on_delete=models.CASCADE, related_name="ranked_matches", db_index=False
    )
    target = models.ForeignKey(
        Bill, on_delete=models.CASCADE, related_name="matched_by"
    )
    rank = models.PositiveSmallIntegerField()
    similarity_score = models.FloatField()
    method = models.CharField(max_length=50)
    # A NULL key is a post-cutover match: sort after historical ties, then by target.
    legacy_id = models.BigIntegerField(null=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["source", "rank"], name="unique_bill_match_rank"
            ),
            models.UniqueConstraint(
                fields=["source", "target", "method"], name="unique_bill_match_target"
            ),
            models.CheckConstraint(
                condition=models.Q(rank__range=(1, 50)), name="bounded_bill_match_rank"
            ),
            models.CheckConstraint(
                condition=~models.Q(source=models.F("target")),
                name="distinct_bill_match_target",
            ),
        ]
