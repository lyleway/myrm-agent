"""Eval Framework — Agent behavior quality evaluation.

Public API:
- Types: EvalCase, MultiTurnEvalCase, OnTurnFail, EvalResult, EvalTurnResult, AgentResponse, EvalTimings
- Protocol: AgentExecutor
- Assertions: ToolAssertion, evaluate_tool_assertions
- Runner: EvalRunner
- Matrix: MatrixRunner, MatrixResult, MatrixCellResult
- Loader: load_cases, load_multi_turn_cases
"""

from .ablation_rules import (
    AblationRecommendation,
    ComponentTier,
    derive_ablation_recommendations,
)
from .assertions import (
    CollapsedHit,
    ToolAssertion,
    collapse_retrieval_hits,
    evaluate_post_episode_assertions,
    evaluate_retrieval_assertions,
    evaluate_sandbox_assertions,
    evaluate_semantic_assertions,
    evaluate_state_assertions,
    evaluate_tool_assertions,
)
from .benchmarks import (
    BenchmarkSpec,
    get_benchmark,
    list_benchmarks,
    register_benchmark,
)
from .builder import build_skill_eval_cases, extract_case_from_trajectory
from .canary import (
    CANARY_GUID,
    CANARY_PREAMBLE,
    CanaryScanResult,
    EvalCanaryGate,
    embed_canary_header,
    scan_dataset_canary_integrity,
    verify_canary_presence,
)
from .compaction_assertions import (
    canonicalize_tool_name,
    evaluate_compaction_assertions,
)
from .contamination import (
    DEFAULT_HIDDEN_TEST_PATTERNS,
    ContaminationAuditResult,
    ContaminationViolation,
    ContaminationViolationType,
    audit_episode_trajectory_for_contamination,
    scrub_canary_from_query,
    verify_workspace_clean_of_hidden_tests,
)
from .decontam import (
    HUGGINGFACE_DOMAINS,
    HUGGINGFACE_QUERY_MARKERS,
    normalize_answer,
)
from .failure_clustering import (
    AddressabilityVerdict,
    FailureSignature,
    ProfilePatchProposal,
    SignatureCluster,
    cluster_failure_signatures,
    extract_query_intent,
    is_weak_model_tier,
    sanitize_failure_fingerprint,
)
from .fleet import (
    FleetEvalResult,
    FleetEvalRunner,
    FleetVarianceMetrics,
    calculate_fleet_variance,
)
from .leakage_guard import (
    LeakageAuditResult,
    audit_proposer_prompt_for_leakage,
    filter_search_cases_for_proposer,
    filter_trajectories_for_proposer,
    is_test_case_spec,
    partition_dataset_split,
)
from .loader import load_cases, load_multi_turn_cases
from .matrix import (
    GeneralizationGateMetrics,
    GeneralizationGateVerdict,
    MatrixCellResult,
    MatrixResult,
    MatrixRunner,
    evaluate_generalization_gate,
)
from .plateau import (
    PlateauDiagnosis,
    PlateauMechanism,
    diagnose_plateau,
)
from .protocols import (
    AgentExecutor,
    AgentResponse,
    CompactionAssertion,
    DeterminismReplayResult,
    EvalCase,
    EvalCaseSplit,
    EvalManifest,
    EvalResult,
    EvalTimings,
    EvalTurnResult,
    JudgeConfig,
    MultiTurnEvalCase,
    OnTurnFail,
    OperationalAssuranceCategory,
    PostEpisodeAssertion,
    RetrievalAssertion,
    SandboxAssertion,
    SemanticAssertion,
    SkillABArmMetrics,
    SkillABReportData,
    StateAssertion,
)
from .reporters import JsonlReporter, MarkdownReporter
from .runner import EvalRunner
from .significance import (
    BootstrapCIResult,
    ContinuousMetricsDelta,
    McNemarResult,
    PairedSignificanceAssessment,
    SignificanceVerdict,
    calculate_paired_significance,
)
from .trajectory_analysis import (
    WEIGHTS_RUBRIC_7D,
    FailureMode,
    TrajectoryFailureAnalysis,
    aggregate_failure_modes,
    analyze_turn_failure_mode,
)

__all__ = [
    "CANARY_GUID",
    "CANARY_PREAMBLE",
    "DEFAULT_HIDDEN_TEST_PATTERNS",
    "HUGGINGFACE_DOMAINS",
    "HUGGINGFACE_QUERY_MARKERS",
    "WEIGHTS_RUBRIC_7D",
    "AblationRecommendation",
    "AddressabilityVerdict",
    "AgentExecutor",
    "AgentResponse",
    "BenchmarkSpec",
    "BootstrapCIResult",
    "CanaryScanResult",
    "CollapsedHit",
    "CompactionAssertion",
    "ComponentTier",
    "ContaminationAuditResult",
    "ContaminationViolation",
    "ContaminationViolationType",
    "ContinuousMetricsDelta",
    "DeterminismReplayResult",
    "EvalCanaryGate",
    "EvalCase",
    "EvalCaseSplit",
    "EvalManifest",
    "EvalResult",
    "EvalRunner",
    "EvalTimings",
    "EvalTurnResult",
    "FailureMode",
    "FailureSignature",
    "FleetEvalResult",
    "FleetEvalRunner",
    "FleetVarianceMetrics",
    "GeneralizationGateMetrics",
    "GeneralizationGateVerdict",
    "JsonlReporter",
    "JudgeConfig",
    "LeakageAuditResult",
    "MarkdownReporter",
    "MatrixCellResult",
    "MatrixResult",
    "MatrixRunner",
    "McNemarResult",
    "MultiTurnEvalCase",
    "OnTurnFail",
    "OperationalAssuranceCategory",
    "PairedSignificanceAssessment",
    "PlateauDiagnosis",
    "PlateauMechanism",
    "PostEpisodeAssertion",
    "ProfilePatchProposal",
    "RetrievalAssertion",
    "SandboxAssertion",
    "SemanticAssertion",
    "SignatureCluster",
    "SignificanceVerdict",
    "SkillABArmMetrics",
    "SkillABReportData",
    "StateAssertion",
    "ToolAssertion",
    "TrajectoryFailureAnalysis",
    "aggregate_failure_modes",
    "analyze_turn_failure_mode",
    "audit_episode_trajectory_for_contamination",
    "audit_proposer_prompt_for_leakage",
    "build_skill_eval_cases",
    "calculate_fleet_variance",
    "calculate_paired_significance",
    "canonicalize_tool_name",
    "cluster_failure_signatures",
    "collapse_retrieval_hits",
    "derive_ablation_recommendations",
    "diagnose_plateau",
    "embed_canary_header",
    "evaluate_compaction_assertions",
    "evaluate_generalization_gate",
    "evaluate_post_episode_assertions",
    "evaluate_retrieval_assertions",
    "evaluate_sandbox_assertions",
    "evaluate_semantic_assertions",
    "evaluate_state_assertions",
    "evaluate_tool_assertions",
    "extract_case_from_trajectory",
    "extract_query_intent",
    "filter_search_cases_for_proposer",
    "filter_trajectories_for_proposer",
    "get_benchmark",
    "is_test_case_spec",
    "is_weak_model_tier",
    "list_benchmarks",
    "load_cases",
    "load_multi_turn_cases",
    "normalize_answer",
    "partition_dataset_split",
    "register_benchmark",
    "sanitize_failure_fingerprint",
    "scan_dataset_canary_integrity",
    "scrub_canary_from_query",
    "verify_canary_presence",
    "verify_workspace_clean_of_hidden_tests",
]
