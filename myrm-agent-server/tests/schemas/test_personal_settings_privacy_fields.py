"""The personal settings schema keeps every privacy field the settings page saves."""

from __future__ import annotations

from app.schemas.personal_settings import PersonalSettingsConfigValue

_SAVED = {
    "privacyEnabled": True,
    "privacyS2Action": "warn",
    "privacyS3Action": "redact",
    "privacyDeepScan": False,
    "privacyCustomKeywordsS2": ["Project Falcon"],
    "privacyCustomKeywordsS3": ["vault-7"],
    "privacyCustomPatternsS2": [r"EMP-\d{6}"],
    "privacyCustomPatternsS3": [r"SEC-\d{4}"],
    "privacySensitiveToolsS2": ["browser"],
    "privacySensitiveToolsS3": ["bash"],
    "privacyRouting": {
        "localModel": "qwen3:8b",
        "localBaseUrl": "http://127.0.0.1:11434/v1",
        "s2Strategy": "local",
        "s3Strategy": "block",
        "localFallback": "force_redact_cloud",
    },
}


def test_saved_privacy_settings_survive_validation() -> None:
    kept = PersonalSettingsConfigValue.model_validate(_SAVED).model_dump(exclude_none=True)

    assert {key: kept.get(key) for key in _SAVED} == _SAVED


def test_the_local_endpoint_key_is_not_kept_in_the_plaintext_settings() -> None:
    """The key has its own sealed row; a client that still sends it with the routing must not get it stored here."""
    sent = {"privacyRouting": {"localModel": "qwen3:8b", "localApiKey": "sk-local"}}

    kept = PersonalSettingsConfigValue.model_validate(sent).model_dump()

    assert kept["privacyRouting"] == {"localModel": "qwen3:8b"}


def test_privacy_settings_stay_out_of_the_schema_driven_preferences_form() -> None:
    properties = PersonalSettingsConfigValue.model_json_schema()["properties"]

    for key in _SAVED:
        assert properties[key]["x-ui-section"] == "security"
