"""Tests for compliance audit engine."""

from myrm_agent_harness.runtime.diagnostics.compliance import (
    ComplianceAuditEngine,
    ComplianceStatus,
)


def test_compliance_audit_engine_clean():
    # Initial state clean
    report = ComplianceAuditEngine.evaluate_full_compliance()
    assert report.status == ComplianceStatus.COMPLIANT
    assert report.compliance_score == 100
    assert report.is_fully_compliant is True
    assert len(report.violations) == 0

    d = report.to_dict()
    assert d["status"] == "compliant"
    assert d["compliance_score"] == 100


def test_compliance_audit_custom_business_checks():
    custom_checks = [
        ("Q3_CRON_CLEAN", False, "orphan_cron_job_123", "Found orphan cron job for removed plugin"),
    ]
    report = ComplianceAuditEngine.evaluate_full_compliance(custom_checks=custom_checks)
    assert report.status == ComplianceStatus.WARNING
    assert report.questions["Q3_CRON_CLEAN"] is False
    assert len(report.violations) == 1
    assert report.violations[0].question_id == "Q3_CRON_CLEAN"


def test_the_business_layer_reports_a_registry_it_owns_under_the_registry_question():
    """The tool safety records live with the agent that routed them; a registry of the business layer is reported."""
    report = ComplianceAuditEngine.evaluate_full_compliance(
        custom_checks=[("Q2_REGISTRY_CLEAN", False, "ghost_plugin_alpha", "Tools of a removed server are still listed")]
    )

    assert report.questions["Q2_REGISTRY_CLEAN"] is False
    assert [v.target for v in report.violations] == ["ghost_plugin_alpha"]
    assert report.is_fully_compliant is False
