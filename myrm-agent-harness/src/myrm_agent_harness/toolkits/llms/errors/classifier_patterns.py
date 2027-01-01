"""Provider error-message patterns used by the LLM failure classifier.

Every regex here was compiled once at import time for the classifier's multi-probe
pipeline; they are pure data, so they live apart from the classification logic that
consumes them.

[INPUT]
- re (POS: 正则编译)

[OUTPUT]
- 限额/过载/计费/鉴权/超时/TLS/溢出/策略/WAF 等预编译模式与关键词表

[POS]
Pattern table for ``classifier.py``. Kept in its own module so the classifier reads as
a decision pipeline rather than a wall of regexes, and so a pattern can be audited on
its own. The ``_CLOUDFLARE_CHALLENGE_RE`` alias keeps the older call-site name.
"""

from __future__ import annotations

import re

# ============================================================================
# Rate limit / overload
# ============================================================================

# Explicit rate-limit wording (including Cerebras per-minute `token_quota_exceeded`).
# Bare HTTP 429 status is intentionally excluded here so 429 quota/plan exhaustion can
# disambiguate first and non-429 messages mentioning "429" (e.g. "line 429") never hijack.
_RATE_LIMIT_RE = re.compile(
    r"\btpm\b|tokens per minute|rate.?limit|too many requests|throttl"
    r"|resource.?exhausted|requests per (?:minute|hour|day)"
    r"|rate increased too quickly|too many concurrent requests"
    r"|servicequotaexceededexception|\btoken_quota_exceeded\b",
    re.IGNORECASE,
)

# HTTP-context-anchored 429 status pattern for plain exceptions that carry no parsed
# `status_code` attribute (e.g. `Exception("Error code: 429 - ...")`). Deliberately avoids
# matching bare digits inside non-status prose such as "Invalid JSON syntax at line 429".
_HTTP_429_STATUS_RE = re.compile(
    r"^\s*429\b"
    r"|\b(?:https?|status(?:[ _-]?code)?|response(?:[ _-]?code)?|http(?:[ _-]?status)?"
    r"|api\s+error|error(?:\s+code)?|returned|got)\b[\s:=#\"'(]{0,6}429\b"
    r"|[\"'](?:status|code|http_code)[\"']\s*[:=]\s*[\"']?429\b",
    re.IGNORECASE,
)

_OVERLOADED_RE = re.compile(
    r"overloaded(?:_error)?|high.?demand|capacity.?(?:exceeded|full)"
    r"|\b529\b|service.?unavailable|\b502\b|\b503\b|\b504\b",
    re.IGNORECASE,
)

_OVERLOADED_503_RE = re.compile(
    r"(?:service.?unavailable|503).*(?:overload|capacity|high.?demand)"
    r"|(?:overload|capacity|high.?demand).*(?:service.?unavailable|503)",
    re.IGNORECASE,
)

# ============================================================================
# Billing / auth / timeout
# ============================================================================

# Structured vendor error codes/types that unambiguously signal exhausted balance,
# spend/plan caps, or missing subscription rather than a transient rate limit.
_BILLING_ERROR_CODES: frozenset[str] = frozenset(
    {
        "insufficient_quota",
        "billing_not_active",
        "payment_required",
        "insufficient_credits",
        "insufficient_balance",
        "insufficient_balance_error",
        "balance_depleted",
        "credit_balance_exhausted",
        "api_key_spend_limit_exceeded",
        "project_spend_limit_exceeded",
        "organization_spend_limit_exceeded",
        "organization_usage_limit_exceeded",
        "member_spend_cap_exceeded",
        "gousagelimiterror",
        "freeusagelimiterror",
        "budgetlimiterror",
        "creditlimitexceeded",
        "arrearage",
        "invalidsubscription",
        "1308",
        "1311",
    }
)

_BILLING_RE = re.compile(
    r"billing|insufficient.?(?:balance|funds|credits|quota)|payment.?required|exceeded.?(?:plan|budget|quota)"
    r"|credit.?balance|\b402\b|run out of credits|used all available credits|grok subscription"
    r"|余额不足|额度不足|请充值|欠费|无可用资源包|account is deactivated|top up your credits"
    r"|\b(?:go|free|budget)usagelimiterror\b|\bcreditlimitexceeded\b"
    r"|\b(?:credit_balance_exhausted|(?:api_key|project|organization)_spend_limit_exceeded"
    r"|organization_usage_limit_exceeded|member_spend_cap_exceeded)\b"
    r"|\barrearage\b|(?:make sure your )?account is (?:not )?in good standing"
    r"|\binvalidsubscription\b|does not have a valid.{0,20}subscription|\bpackage has expired\b"
    r"|[\"']code[\"']\s*:\s*[\"']?(?:1308|1311)\b",
    re.IGNORECASE,
)

_AUTH_RE = re.compile(
    r"invalid.?api.?key|incorrect api key|unauthorized|\b401\b|\b403\b"
    r"|authentication|access.?denied|forbidden|permission.?(?:error|denied)"
    r"|api.?key.?(?:revoked|invalid|deactivated|expired)|token.?(?:has )?expired",
    re.IGNORECASE,
)

_TIMEOUT_RE = re.compile(
    r"\btimeout\b|timed.?out|deadline.?exceeded|connection.?(?:error|reset|refused)"
    r"|network.?(?:error|request failed)|fetch.?failed|socket.?hang.?up"
    r"|\b499\b"
    r"|server disconnected|unexpected eof|connection was closed",
    re.IGNORECASE,
)

# Transient TLS transport trace: SSL/TLS/handshake wording. The classifier tests
# it after the rejected-certificate rule (tls_rejection.py), so a text that
# carries a hard certificate signal never gets here. Covers Bun's mislabeled
# "unknown certificate verification error" (reset mid-handshake, no certificate
# ever rejected) and Python SSLEOFError / BrokenPipeError wordings that
# _TIMEOUT_RE misses ("unexpected_eof" with underscores, "eof occurred in
# violation of protocol", "broken pipe").
_TLS_TRANSPORT_RE = re.compile(
    r"\bssl\b|\btls\b|handshake"
    r"|unknown[ _]certificate[ _]verification|certificate verification error"
    r"|cert\.? ?verify|ssl routines"
    r"|unexpected.?eof|eof occurred in violation of protocol|broken pipe"
    r"|wrong version number|bad record|decryption failed"
    r"|ssl3_|tlsv1",
    re.IGNORECASE,
)

# ============================================================================
# Context / payload overflow
# ============================================================================

_OVERFLOW_EXACT_RE = re.compile(
    r"|".join(
        [
            r"request_too_large",
            r"context[_ ]?length[_ ]?exceeded",
            r"maximum context length",
            r"(?:model[_ ]?)?context[_ ]?window[_ ]?exceeded",
            r"exceeds?[_ ](?:the[_ ])?model.?s?[_ ]?(?:maximum[_ ])?context",
            r"prompt is too long",
            r"model token limit",
            r"exceed context limit",
            r"request exceeds the maximum size",
            r"request size exceeds",
            r"exceeds the max_model_len",
            r"max_model_len",
            r"maximum model length",
            r"slot context",
            r"n_ctx_slot",
            r"exceeds the maximum number of input tokens",
            r"token.?limit.?exceeded",
            r"prompt exceeds max length",
            r"tokens in request more than max tokens allowed",
            r"total message size.*exceeds limit",
            r"context size has been exceeded",
            r"available context size",
            r"input tokens exceed",
            # Bedrock Converse wordings (Claude, Llama and Mistral say the first, Nova the second)
            r"input is too long for requested model",
            r"too many input tokens",
            # Overflow answers that carry no dedicated error code, so the sentence is the only signal: Gemini,
            # Cohere, TGI servers (Together, Hugging Face) and other OpenAI-compatible hosts.
            r"exceeds the maximum number of tokens allowed",
            r"too many tokens: total number of tokens",
            r"`?inputs`? tokens \+ `?max_new_tokens`? must be",
            r"maximum context limit",
            r"longer than the model.?s (?:maximum )?context length",
        ]
    ),
    re.IGNORECASE,
)

_OVERFLOW_COMPOUND_CHECKS: list[tuple[re.Pattern[str], ...]] = [
    (
        re.compile(r"max_tokens", re.IGNORECASE),
        re.compile(r"exceed", re.IGNORECASE),
        re.compile(r"context", re.IGNORECASE),
    ),
    (
        re.compile(r"input length", re.IGNORECASE),
        re.compile(r"exceed", re.IGNORECASE),
        re.compile(r"context", re.IGNORECASE),
    ),
    (re.compile(r"413", re.IGNORECASE), re.compile(r"too large", re.IGNORECASE)),
    # Cerebras: "Current length is 20000 while limit is 8192"
    (re.compile(r"current length is", re.IGNORECASE), re.compile(r"while limit is", re.IGNORECASE)),
    # "Maximum input length is 32768 tokens, but got 40000 tokens." (a length in characters is not an overflow)
    (re.compile(r"maximum input length is", re.IGNORECASE), re.compile(r"tokens", re.IGNORECASE)),
]

_OVERFLOW_CN_KEYWORDS = (
    "上下文过长",
    "上下文超出",
    "上下文长度超",
    "超出最大上下文",
    "请压缩上下文",
)

_PAYLOAD_TOO_LARGE_RE = re.compile(
    r"payload too large"
    r"|request entity too large"
    r"|request body too large"
    r"|client intended to send too large body"
    r"|body size exceeds"
    r"|payload size exceeds"
    r"|payload exceeds"
    r"|request body exceeds"
    r"|request size exceeds"
    r"|entity too large"
    r"|client_max_body_size"
    r"|exceeded the maximum request size"
    r"|exceeds.+maximum.+request.+size"
    r"|maximum payload size exceeded"
    r"|body exceeds size limit"
    r"|request exceeds maximum.+size",
    re.IGNORECASE,
)

# ============================================================================
# Provider / model semantics
# ============================================================================

_PROVIDER_FORMAT_400_RE = re.compile(
    r"must be in JSON format|InvalidParameter.*(?:function|arguments)"
    r"|schema validation error|invalid format|invalid json format|valid JSON",
    re.IGNORECASE,
)

_MODEL_NOT_FOUND_RE = re.compile(
    r"is not a valid model|invalid model|model not found|model_not_found"
    r"|does not exist|no such model|unknown model|unsupported model"
    r"|no endpoints found that support tool use"
    r"|no available channel(?: for model)?",
    re.IGNORECASE,
)

_CN_TRANSIENT_RATE_SIGNALS = (
    "稍后重试",
    "稍后再试",
    "请稍候",
    "每分钟",
    "每秒",
    "并发",
)

_USAGE_LIMIT_TRANSIENT_SIGNALS = [
    "try again",
    "retry",
    "resets at",
    "reset in",
    "wait",
    "requests remaining",
    "periodic",
    "window",
    *_CN_TRANSIENT_RATE_SIGNALS,
]

# Short rate-window tokens (RPM/TPM/per-second/per-minute) that signal a transient throttle
# even when the surrounding message mentions a plan or usage limit. Deliberately excludes
# daily/weekly/monthly windows so long-period exhaustion stays BILLING.
_SHORT_RATE_WINDOW_RE = re.compile(
    r"\b(?:rpm|tpm|qps|qpm)\b|per[\s-]+(?:second|minute)",
    re.IGNORECASE,
)

# Long-period / per-key / subscription-plan quota exhaustion phrases commonly returned with
# HTTP 429. Even when paired with "Resets at <date>" or "wait until tomorrow", these are NOT
# transient short-window rate limits; only an explicit short-window rate signal overrides them.
_HARD_PERIOD_QUOTA_RE = re.compile(
    r"\bkey\s+limit\s+exceeded\b"
    r"|\b(?:monthly|daily|weekly|token\s*plan)\s+(?:(?:usage|spend(?:ing)?|credit)\s+)?limits?\b"
    r"|(?:本月|每月|每周|每日|今日|套餐|token\s*plan)\s*(?:使用|用量|额度|配额)?\s*(?:已用完|已耗尽|已达上限|上限|限额)"
    r"|超出(?:套餐|本月|每月|每周|每日|今日)(?:使用|用量|额度|配额)?限额",
    re.IGNORECASE,
)

# Generic plan/account/subscription/usage exhaustion phrasing that requires an explicit
# exhaustion verb (preventing false positives on docs hints like "See usage limits at ...").
# Demoted to RATE_LIMIT when any transient retry/window signal is present.
_SOFT_USAGE_LIMIT_RE = re.compile(
    r"\b(?:plan|account|subscription|usage)\s+(?:(?:usage|spend(?:ing)?|credit)\s+)?limits?\b"
    r"[^.\n]{0,40}\b(?:exceeded|reached|exhausted|hit|met|capped)\b"
    r"|\b(?:exceeded|reached|hit|exhausted|surpassed)\b[^.\n]{0,40}"
    r"\b(?:plan|account|subscription|usage)\s+(?:(?:usage|spend(?:ing)?|credit)\s+)?limits?\b"
    r"|(?:用量|额度|配额)(?:已达)?上限|(?:用量|额度|配额)已用完",
    re.IGNORECASE,
)

_USAGE_LIMIT_PATTERNS = ["usage limit", "quota", "limit exceeded", "key limit exceeded"]

# Provider refusals of the prompt or the reply on policy grounds: Azure's `content_filter`,
# `ResponsibleAIPolicyViolation` and "content management policy" sentence (a gateway may drop its code),
# DashScope's `data_inspection_failed` and "may contain inappropriate content", Codex's cybersecurity flag,
# MiniMax's `new_sensitive` (1027) and "Content Exists Risk". The spaced phrase "content filter" does not match, so
# prose that merely mentions a filter never turns a rejected request into a safety block.
_SAFETY_BLOCK_RE = re.compile(
    r"content_?policy_?violation|violating our usage policy|safety system"
    r"|content filtered|responsible ai policy|safety block"
    r"|content_filter|responsibleaipolicyviolation|content management policy"
    r"|data_inspection_failed|may contain inappropriate content|flagged for possible cybersecurity risk"
    r"|\bnew_sensitive\b|content exists risk",
    re.IGNORECASE,
)

# Anthropic refuses replayed reasoning in four wordings: a block signed for another prompt ("Invalid `signature` in
# `thinking` block"), a redacted one whose opaque data no longer checks out ("Invalid `data` in `redacted_thinking`
# block"), an edited one ("`thinking` blocks in the latest assistant message cannot be modified") and a tool turn that
# lost its leading block ("Expected `thinking` or `redacted_thinking`, but found `text`").
_THINKING_SIGNATURE_RE = re.compile(
    r"signature.*thinking|thinking.*signature"
    r"|invalid .{0,2}data.{0,2} in .{0,2}redacted_thinking"
    r"|expected .{0,2}thinking.{0,2} or .{0,2}redacted_thinking"
    r"|thinking.{0,2} blocks? in the (?:latest|final) assistant message cannot be modified",
    re.IGNORECASE,
)

_REASONING_MANDATORY_RE = re.compile(
    r"(?:reasoning|thinking).*?(?:mandatory|cannot be disabled|required|must be enabled|cannot be omitted)"
    r"|cannot disable (?:reasoning|thinking)"
    r"|reasoning_effort.*?(?:not supported|unrecognized|invalid|does not support|required|must not be disabled)"
    r"|thinking_budget.*?(?:required|must be provided|invalid)"
    r"|unsupported.*?(?:reasoning|thinking)",
    re.IGNORECASE,
)

_DUPLICATE_TOOL_USE_ID_RE = re.compile(
    r"tool_use.{0,40}(?:unique|duplicate|duplicat|must be)"
    r"|duplicate.{0,40}tool_use"
    r"|tool_call_id.{0,40}(?:unique|duplicate|duplicat|must be)"
    r"|(?:unique|duplicate).{0,40}tool_call_id"
    r"|messages\.\d+\.tool_calls\.\d+\.id",
    re.IGNORECASE,
)

# ============================================================================
# Multimodal / long-context tier
# ============================================================================

_IMAGE_TOO_LARGE_RE = re.compile(
    r"image exceeds|image.{0,6}too.{0,3}large|image_too_large|image size exceeds"
    r"|exceeds.+per.?image.+limit"
    r"|image.?dimensions?.+exceed|dimensions?.+exceed.+(?:maximum|max|limit|allowed)"
    r"|exceeds.+(?:maximum|max).+(?:allowed )?size.+\d+",
    re.IGNORECASE,
)

_LONG_CONTEXT_TIER_RE = re.compile(
    r"extra usage.+(?:required|needed).+long context",
    re.IGNORECASE,
)

_MEDIA_REJECTED_RE = re.compile(
    r"does not (?:support|accept) (?:image|vision|multimodal|media)"
    r"|(?:image|image_url|input_image|vision|multimodal|media).+(?:not supported|not available|unsupported|not allowed|not enabled|rejected)"
    r"|unsupported.+(?:image_url|input_image|multimodal|vision|image content)"
    r"|cannot process (?:image|media|multimodal)"
    r"|model does not have vision"
    r"|(?:only supports? text|text[- ]only model)"
    r"|(?:content|message|part) type.+image.+(?:not supported|unsupported|invalid)"
    r"|invalid (?:content|message|part) type.+image"
    r"|不支持(?:图片|图像|视觉|多模态)",
    re.IGNORECASE,
)

# ============================================================================
# Provider policy / WAF challenge
# ============================================================================

_PROVIDER_POLICY_BLOCKED_RE = re.compile(
    r"no endpoints available matching your (?:guardrail|data policy)"
    r"|organization has been (?:disabled|suspended|blocked)"
    r"|third[- ]party (?:client|app|application|integration|tool).*(?:not (?:permitted|allowed|supported|authorized)|disallowed|restricted)"
    r"|(?:not (?:authorized|permitted|allowed|supported)|unauthorized).*(?:third[- ]party|external|direct api)"
    r"|credential is not authorized for (?:direct )?(?:api|third[- ]party|client) access"
    r"|subscription tier does not allow (?:external|api|tool)"
    r"|claude (?:pro|max|team)? (?:subscription|account).*(?:not (?:permitted|allowed|supported)|requires? (?:extra|approved)|extra usage credits)"
    r"|(?:extra )?usage credits required"
    r"|only available (?:via|in) (?:claude code|official|claude\.ai)"
    r"|blocked by (?:provider|anthropic) policy",
    re.IGNORECASE,
)

_WAF_CHALLENGE_RE = re.compile(
    r"challenges\.cloudflare\.com"
    r"|cf-turnstile"
    r"|cf-ray"
    r"|cf_chl_opt"
    r"|just a moment\.{3}"
    r"|attention required!? \| cloudflare"
    r"|error code:? (?:1020|1015|1006|1007|1008)"
    r"|cloudflare-nginx"
    r"|challenge-platform"
    r"|verify you are human"
    r"|checking your browser before accessing"
    r"|ddos protection by cloudflare"
    r"|x-amzn-waf-action"
    r"|request blocked by (?:aws )?waf"
    r"|blocked by administrative rules"
    r"|akamaighost"
    r"|access denied.*?permission to access"
    r"|generated by cloudfront"
    r"|blocked by web application firewall"
    r"|waf block(?:ed)?"
    r"|waf challenge"
    r"|(?:ip|client) (?:address )?(?:is )?blocked"
    r"|blocked by security policy"
    r"|access denied by security"
    r"|bot (?:traffic|detection|protection|challenge)"
    r"|turnstile[-_ ]required",
    re.IGNORECASE,
)
_CLOUDFLARE_CHALLENGE_RE = _WAF_CHALLENGE_RE
