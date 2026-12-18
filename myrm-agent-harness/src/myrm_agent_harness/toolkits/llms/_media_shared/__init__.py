"""Shared data types and normalization for media generation.

[OUTPUT]
- types: ModeCapabilities, ProviderModeCapabilities, NormalizationRecord, SizeSpec
- normalization: resolve_closest_ratio, resolve_closest_size, resolve_closest_duration, normalize_params
- upstream_failures: SubmitOutcome, UpstreamRefusedError, classify_submit_failure, is_transient_read_failure

[POS]
Provider mode-capability types and the normalization engine that video generation uses to fit requested parameters to
the values a provider supports, plus the classification of failed provider calls that decides what a media engine may
send or read again.
"""
