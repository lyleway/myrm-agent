"""Security facade: process-wide Managed Approval Policy for external consumers.

External consumers import here instead of reaching into ``agent.security``.

[INPUT]
- agent.security.managed_approval_policy::ManagedApprovalPolicy / get_process_managed_approval_policy (POS: 进程级托管审批策略)
- agent.middlewares.security.outbound_privacy_guard::set_process_privacy_policy / sanitize_outbound_text (POS: Wire-level half of the privacy layer: the guardrail middleware covers the agent loop, this guard covers every other TransportChatModel call.)
- agent.middlewares.security.privacy_preview::PrivacyPreview / preview_privacy_policy (POS: Dry run of the privacy layer for a settings page: what the model would see for a text, with nothing recorded.)
- agent.resilience.task_airbag::arm_task_airbag (POS: 挂机安全气囊武装与快照捕捉)
- agent.security.guards::set_untrusted_ingress / untrusted_ingress_scope / is_untrusted_ingress_active (POS: 不可信入口围栏开关：整轮置位、按作用域置位并还原、读取当前状态)
- toolkits.computer_use.screen_detector::ScreenDetector / get_default_screen_detector / hid_idle_seconds (POS: 桌面锁屏探针与硬件输入空闲读数)
- toolkits.computer_use.capture_exclusion::exclude_capture_windows (POS: 宿主遮罩窗的截图排除注入)
- toolkits.computer_use.types::ScreenLockState (POS: 锁屏状态共享类型)
- core.security.guards.privacy_ladder::PrivacyFailClosedViolationError (POS: 隐私梯度阻断异常，宿主按类型拦截并提示用户)
- core.security.missing_semantics::MissingSemanticsBlockedError (POS: 缺失语义门禁阻断异常，宿主按类型拦截并提示用户)
- core.security.safe_git::GitHardeningError / HARDENED_GIT_ENV / hardened_git_argv / hardened_git_argv_async / require_own_repository (POS: 应用自己发起的 git 命令所用的加固 argv 与写树命令的无提示环境，仓库自带配置无法借此执行程序，且文件夹的仓库必须是它自己的)
- utils.url_syntax::parse_outbound_url (POS: 外发 URL 的规范写法与语法校验，返回规范 URL 与主机名，或拒绝原因)
- core.security.credential_binding::CredentialBinding (POS: 凭据可填入的网站来源与桌面应用，按规范写法规范化)
- toolkits.browser.session.site_sign_out::SignOutBlockedError, sign_out_of_contexts, delete_saved_sessions_of (POS: 撤销某网站的登录，凭据删除或改绑到别的网站时使用；某个浏览器无法清除存储时抛出阻断异常)

[OUTPUT]
- myrm_agent_harness.api.security → server 统一安全策略、隐私策略预演、挂机安全气囊、锁屏/在场探针与遮罩窗截图排除、隐私与缺失语义门禁阻断异常、加固 git 命令 argv 导出接口、外发 URL 的规范写法与语法校验、凭据绑定（CredentialBinding）、撤销某网站的登录（sign_out_of_contexts / delete_saved_sessions_of）及其阻断异常（SignOutBlockedError）
"""

from __future__ import annotations

from importlib import import_module
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from myrm_agent_harness.agent.middlewares.security.outbound_privacy_guard import (
        sanitize_outbound_text,
        set_process_privacy_policy,
    )
    from myrm_agent_harness.agent.middlewares.security.privacy_preview import PrivacyPreview, preview_privacy_policy
    from myrm_agent_harness.agent.resilience.task_airbag import (
        TaskAirbagDiffSummary,
        TaskAirbagManifest,
        TaskAirbagStatus,
        arm_task_airbag,
        get_task_airbag_diff,
        rollback_task_airbag,
        rollback_task_airbag_with_rescue,
    )
    from myrm_agent_harness.agent.security.batch_risk import (
        BatchApprovalItem,
        BatchItemRiskLevel,
        BatchRiskItemDetail,
        BatchRiskReport,
        classify_batch_approval_risk,
    )
    from myrm_agent_harness.agent.security.detection.content_boundary import detect_suspicious, wrap_untrusted
    from myrm_agent_harness.agent.security.guards import (
        TaintLabel,
        get_taint_tracker,
        is_untrusted_ingress_active,
        set_untrusted_ingress,
        untrusted_ingress_scope,
    )
    from myrm_agent_harness.agent.security.managed_approval_policy import (
        ManagedApprovalPolicy,
        configure_process_managed_approval_policy,
        get_process_managed_approval_policy,
        get_process_managed_approval_revision,
        load_managed_approval_policy_from_env,
    )
    from myrm_agent_harness.core.security.credential_binding import CredentialBinding
    from myrm_agent_harness.core.security.guards.privacy_ladder import PrivacyFailClosedViolationError
    from myrm_agent_harness.core.security.missing_semantics import MissingSemanticsBlockedError
    from myrm_agent_harness.core.security.safe_git import (
        HARDENED_GIT_ENV,
        GitHardeningError,
        hardened_git_argv,
        hardened_git_argv_async,
        require_own_repository,
    )
    from myrm_agent_harness.core.security.spend.spend_governor import SpendGovernor, SpendGovernorConfig
    from myrm_agent_harness.toolkits.browser.session.site_sign_out import (
        SignOutBlockedError,
        delete_saved_sessions_of,
        sign_out_of_contexts,
    )
    from myrm_agent_harness.toolkits.code_execution.security.workspace_snapshot import (
        WorkspaceSnapshotResult,
        create_workspace_snapshot,
        rollback_workspace_snapshot,
    )
    from myrm_agent_harness.toolkits.computer_use.capture_exclusion import exclude_capture_windows
    from myrm_agent_harness.toolkits.computer_use.screen_detector import (
        ScreenDetector,
        get_default_screen_detector,
        hid_idle_seconds,
    )
    from myrm_agent_harness.toolkits.computer_use.types import ScreenLockState
    from myrm_agent_harness.toolkits.ssh_remote import ReadOnlySSHValidator
    from myrm_agent_harness.utils.url_syntax import parse_outbound_url
    from myrm_agent_harness.utils.url_utils import (
        clear_dynamic_blocked_hostnames,
        register_blocked_hostnames,
        unregister_blocked_hostnames,
    )

_EXPORTS: dict[str, tuple[str, str]] = {
    "HARDENED_GIT_ENV": ("myrm_agent_harness.core.security.safe_git", "HARDENED_GIT_ENV"),
    "BatchApprovalItem": ("myrm_agent_harness.agent.security.batch_risk", "BatchApprovalItem"),
    "BatchItemRiskLevel": ("myrm_agent_harness.agent.security.batch_risk", "BatchItemRiskLevel"),
    "BatchRiskItemDetail": ("myrm_agent_harness.agent.security.batch_risk", "BatchRiskItemDetail"),
    "BatchRiskReport": ("myrm_agent_harness.agent.security.batch_risk", "BatchRiskReport"),
    "CredentialBinding": ("myrm_agent_harness.core.security.credential_binding", "CredentialBinding"),
    "GitHardeningError": ("myrm_agent_harness.core.security.safe_git", "GitHardeningError"),
    "ManagedApprovalPolicy": ("myrm_agent_harness.agent.security.managed_approval_policy", "ManagedApprovalPolicy"),
    "MissingSemanticsBlockedError": (
        "myrm_agent_harness.core.security.missing_semantics",
        "MissingSemanticsBlockedError",
    ),
    "PrivacyFailClosedViolationError": (
        "myrm_agent_harness.core.security.guards.privacy_ladder",
        "PrivacyFailClosedViolationError",
    ),
    "PrivacyPreview": ("myrm_agent_harness.agent.middlewares.security.privacy_preview", "PrivacyPreview"),
    "ReadOnlySSHValidator": ("myrm_agent_harness.toolkits.ssh_remote", "ReadOnlySSHValidator"),
    "ScreenDetector": ("myrm_agent_harness.toolkits.computer_use.screen_detector", "ScreenDetector"),
    "ScreenLockState": ("myrm_agent_harness.toolkits.computer_use.types", "ScreenLockState"),
    "SignOutBlockedError": ("myrm_agent_harness.toolkits.browser.session.site_sign_out", "SignOutBlockedError"),
    "SpendGovernor": ("myrm_agent_harness.core.security.spend.spend_governor", "SpendGovernor"),
    "SpendGovernorConfig": ("myrm_agent_harness.core.security.spend.spend_governor", "SpendGovernorConfig"),
    "TaintLabel": ("myrm_agent_harness.agent.security.guards", "TaintLabel"),
    "TaskAirbagDiffSummary": ("myrm_agent_harness.agent.resilience.task_airbag", "TaskAirbagDiffSummary"),
    "TaskAirbagManifest": ("myrm_agent_harness.agent.resilience.task_airbag", "TaskAirbagManifest"),
    "TaskAirbagStatus": ("myrm_agent_harness.agent.resilience.task_airbag", "TaskAirbagStatus"),
    "WorkspaceSnapshotResult": (
        "myrm_agent_harness.toolkits.code_execution.security.workspace_snapshot",
        "WorkspaceSnapshotResult",
    ),
    "arm_task_airbag": ("myrm_agent_harness.agent.resilience.task_airbag", "arm_task_airbag"),
    "classify_batch_approval_risk": ("myrm_agent_harness.agent.security.batch_risk", "classify_batch_approval_risk"),
    "clear_dynamic_blocked_hostnames": ("myrm_agent_harness.utils.url_utils", "clear_dynamic_blocked_hostnames"),
    "configure_process_managed_approval_policy": (
        "myrm_agent_harness.agent.security.managed_approval_policy",
        "configure_process_managed_approval_policy",
    ),
    "create_workspace_snapshot": (
        "myrm_agent_harness.toolkits.code_execution.security.workspace_snapshot",
        "create_workspace_snapshot",
    ),
    "delete_saved_sessions_of": (
        "myrm_agent_harness.toolkits.browser.session.site_sign_out",
        "delete_saved_sessions_of",
    ),
    "detect_suspicious": ("myrm_agent_harness.agent.security.detection.content_boundary", "detect_suspicious"),
    "exclude_capture_windows": (
        "myrm_agent_harness.toolkits.computer_use.capture_exclusion",
        "exclude_capture_windows",
    ),
    "get_default_screen_detector": (
        "myrm_agent_harness.toolkits.computer_use.screen_detector",
        "get_default_screen_detector",
    ),
    "get_process_managed_approval_policy": (
        "myrm_agent_harness.agent.security.managed_approval_policy",
        "get_process_managed_approval_policy",
    ),
    "get_process_managed_approval_revision": (
        "myrm_agent_harness.agent.security.managed_approval_policy",
        "get_process_managed_approval_revision",
    ),
    "get_taint_tracker": ("myrm_agent_harness.agent.security.guards", "get_taint_tracker"),
    "get_task_airbag_diff": ("myrm_agent_harness.agent.resilience.task_airbag", "get_task_airbag_diff"),
    "hardened_git_argv": ("myrm_agent_harness.core.security.safe_git", "hardened_git_argv"),
    "hardened_git_argv_async": ("myrm_agent_harness.core.security.safe_git", "hardened_git_argv_async"),
    "hid_idle_seconds": ("myrm_agent_harness.toolkits.computer_use.screen_detector", "hid_idle_seconds"),
    "is_untrusted_ingress_active": ("myrm_agent_harness.agent.security.guards", "is_untrusted_ingress_active"),
    "load_managed_approval_policy_from_env": (
        "myrm_agent_harness.agent.security.managed_approval_policy",
        "load_managed_approval_policy_from_env",
    ),
    "parse_outbound_url": ("myrm_agent_harness.utils.url_syntax", "parse_outbound_url"),
    "preview_privacy_policy": (
        "myrm_agent_harness.agent.middlewares.security.privacy_preview",
        "preview_privacy_policy",
    ),
    "register_blocked_hostnames": ("myrm_agent_harness.utils.url_utils", "register_blocked_hostnames"),
    "require_own_repository": ("myrm_agent_harness.core.security.safe_git", "require_own_repository"),
    "rollback_task_airbag": ("myrm_agent_harness.agent.resilience.task_airbag", "rollback_task_airbag"),
    "rollback_task_airbag_with_rescue": (
        "myrm_agent_harness.agent.resilience.task_airbag",
        "rollback_task_airbag_with_rescue",
    ),
    "rollback_workspace_snapshot": (
        "myrm_agent_harness.toolkits.code_execution.security.workspace_snapshot",
        "rollback_workspace_snapshot",
    ),
    "sanitize_outbound_text": (
        "myrm_agent_harness.agent.middlewares.security.outbound_privacy_guard",
        "sanitize_outbound_text",
    ),
    "set_process_privacy_policy": (
        "myrm_agent_harness.agent.middlewares.security.outbound_privacy_guard",
        "set_process_privacy_policy",
    ),
    "set_untrusted_ingress": ("myrm_agent_harness.agent.security.guards", "set_untrusted_ingress"),
    "sign_out_of_contexts": ("myrm_agent_harness.toolkits.browser.session.site_sign_out", "sign_out_of_contexts"),
    "unregister_blocked_hostnames": ("myrm_agent_harness.utils.url_utils", "unregister_blocked_hostnames"),
    "untrusted_ingress_scope": ("myrm_agent_harness.agent.security.guards", "untrusted_ingress_scope"),
    "wrap_untrusted": ("myrm_agent_harness.agent.security.detection.content_boundary", "wrap_untrusted"),
}

__all__ = [
    "HARDENED_GIT_ENV",
    "BatchApprovalItem",
    "BatchItemRiskLevel",
    "BatchRiskItemDetail",
    "BatchRiskReport",
    "CredentialBinding",
    "GitHardeningError",
    "ManagedApprovalPolicy",
    "MissingSemanticsBlockedError",
    "PrivacyFailClosedViolationError",
    "PrivacyPreview",
    "ReadOnlySSHValidator",
    "ScreenDetector",
    "ScreenLockState",
    "SignOutBlockedError",
    "SpendGovernor",
    "SpendGovernorConfig",
    "TaintLabel",
    "TaskAirbagDiffSummary",
    "TaskAirbagManifest",
    "TaskAirbagStatus",
    "WorkspaceSnapshotResult",
    "arm_task_airbag",
    "classify_batch_approval_risk",
    "clear_dynamic_blocked_hostnames",
    "configure_process_managed_approval_policy",
    "create_workspace_snapshot",
    "delete_saved_sessions_of",
    "detect_suspicious",
    "exclude_capture_windows",
    "get_default_screen_detector",
    "get_process_managed_approval_policy",
    "get_process_managed_approval_revision",
    "get_taint_tracker",
    "get_task_airbag_diff",
    "hardened_git_argv",
    "hardened_git_argv_async",
    "hid_idle_seconds",
    "is_untrusted_ingress_active",
    "load_managed_approval_policy_from_env",
    "parse_outbound_url",
    "preview_privacy_policy",
    "register_blocked_hostnames",
    "require_own_repository",
    "rollback_task_airbag",
    "rollback_task_airbag_with_rescue",
    "rollback_workspace_snapshot",
    "sanitize_outbound_text",
    "set_process_privacy_policy",
    "set_untrusted_ingress",
    "sign_out_of_contexts",
    "unregister_blocked_hostnames",
    "untrusted_ingress_scope",
    "wrap_untrusted",
]


def __getattr__(name: str) -> object:
    try:
        module_name, attr_name = _EXPORTS[name]
    except KeyError as exc:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}") from exc

    value = getattr(import_module(module_name), attr_name)
    globals()[name] = value
    return value


def __dir__() -> list[str]:
    return sorted(set(__all__ + [name for name in globals() if not name.startswith("_")]))
