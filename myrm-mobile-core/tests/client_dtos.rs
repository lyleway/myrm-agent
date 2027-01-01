//! Session / turn / approval DTO parsers and the read-vs-write retry policy.

use myrm_mobile_core::{
    parse_mobile_sessions_response, parse_tool_approval_event, parse_turn_state_response,
    retry_decision, DisplayMode, RetryFailureKind, TimeoutBehavior,
};

#[test]
fn turn_state_and_mobile_sessions_parsers_are_strict() {
    let turn = parse_turn_state_response(
        r#"{"success":true,"data":{"running":true,"awaitingApproval":true}}"#.to_string(),
    )
    .unwrap();
    assert!(turn.running);
    assert!(turn.awaiting_approval);
    assert!(parse_turn_state_response(r#"{"data":{"running":true}}"#.to_string()).is_err());
    assert!(parse_turn_state_response("[]".to_string()).is_err());

    let sessions = parse_mobile_sessions_response(
        r#"{"success":true,"data":{"activeSessions":[{"chatId":"c1","agentId":"a1","agentType":"general","agentName":"General","elapsedSeconds":12}],"recentSessions":[{"chatId":"c2","title":"Done","agentId":null,"agentName":null,"updatedAt":"2027-01-01T00:00:00Z"}],"maxConcurrent":3,"availableSlots":2,"curtain":{"available":true,"active":false}}}"#.to_string(),
    )
    .unwrap();
    assert_eq!(sessions.active_sessions.len(), 1);
    assert_eq!(sessions.active_sessions[0].chat_id, "c1");
    assert_eq!(sessions.active_sessions[0].elapsed_seconds, 12.0);
    assert_eq!(sessions.recent_sessions[0].title.as_deref(), Some("Done"));
    assert_eq!(sessions.max_concurrent, 3);
    assert!(sessions.curtain_available);
    assert!(!sessions.curtain_active);
    assert!(parse_mobile_sessions_response(r#"{"data":{}}"#.to_string()).is_err());
}

#[test]
fn tool_approval_event_parses_wire_shape_and_ignores_other_events() {
    let payload = r#"{"type":"tool_approval_request","interruptId":"int-1","data":{"actionRequests":[{"action":"bash_code_execute_tool","args":{"command":"ls"},"description":"run shell","domains":["example.test"]}],"reviewConfigs":[{"allowedDecisions":["approve","reject","edit"],"domainApproval":true,"smartDenied":true,"hideAllowAlways":true,"heldForPerson":true,"isSpend":true,"spendAmount":12.5,"spendCurrency":"USD","actionDigest":"digest-1"}],"extensions":{"timeout":{"seconds":300,"expiresAt":1800000300,"behavior":"deny"},"approval":{"requestId":"req-1","sessionKey":"s","permissionType":"bash","allowAlways":false},"displayMode":"handover"}}}"#;
    let block = format!("data: {payload}\n\n");
    let approval = parse_tool_approval_event(block)
        .unwrap()
        .expect("approval event");
    assert_eq!(approval.request_id, "req-1");
    assert_eq!(approval.interrupt_id.as_deref(), Some("int-1"));
    assert_eq!(approval.tool_name, "bash_code_execute_tool");
    assert_eq!(approval.description, "run shell");
    assert_eq!(approval.domains, vec!["example.test"]);
    assert_eq!(
        approval.allowed_decisions,
        vec!["approve", "reject", "edit"]
    );
    assert_eq!(approval.timeout_seconds, Some(300));
    assert_eq!(approval.expires_at, Some(1_800_000_300));
    assert_eq!(approval.timeout_behavior, TimeoutBehavior::Deny);
    assert_eq!(approval.display_mode, DisplayMode::Handover);
    assert!(approval.held_for_person);
    assert!(approval.smart_denied);
    assert!(approval.hide_allow_always);
    assert!(approval.is_spend);
    assert_eq!(approval.spend_amount.as_deref(), Some("12.5"));
    assert_eq!(approval.spend_currency.as_deref(), Some("USD"));
    assert_eq!(approval.action_digest.as_deref(), Some("digest-1"));
    let args: serde_json::Value = serde_json::from_str(&args_json(&approval)).unwrap();
    assert_eq!(args["command"], "ls");

    let other = "data: {\"type\":\"text\",\"data\":\"hi\"}\n\n".to_string();
    assert_eq!(parse_tool_approval_event(other).unwrap(), None);
    assert_eq!(
        parse_tool_approval_event(": ping\n\n".to_string()).unwrap(),
        None
    );
    assert!(parse_tool_approval_event("data: not-json\n\n".to_string()).is_err());
    assert!(parse_tool_approval_event(
        "data: {\"type\":\"tool_approval_request\"}\n\n".to_string()
    )
    .is_err());
}

fn args_json(approval: &myrm_mobile_core::ToolApprovalRequestDto) -> String {
    approval.args_json.clone()
}

#[test]
fn retry_policy_separates_reads_from_writes_and_exact_session_loss() {
    for method in ["GET", "HEAD", "OPTIONS"] {
        for failure in [
            RetryFailureKind::Timeout,
            RetryFailureKind::Disconnected,
            RetryFailureKind::ServerError,
        ] {
            let decision = retry_decision(method.to_string(), failure);
            assert!(decision.allowed, "{method} {failure:?} may retry");
            assert_eq!(decision.max_attempts, 1);
            assert!(!decision.requires_rehandshake);
        }
    }
    for method in ["POST", "PUT", "PATCH", "DELETE"] {
        for failure in [
            RetryFailureKind::Timeout,
            RetryFailureKind::Disconnected,
            RetryFailureKind::ServerError,
        ] {
            let decision = retry_decision(method.to_string(), failure);
            assert!(
                !decision.allowed,
                "write {method} {failure:?} must never retry automatically"
            );
            assert_eq!(decision.max_attempts, 0);
        }
    }
    for method in ["GET", "POST", "PUT", "PATCH", "DELETE"] {
        let ordinary = retry_decision(method.to_string(), RetryFailureKind::OrdinaryConflict);
        assert!(!ordinary.allowed);
        assert_eq!(ordinary.max_attempts, 0);
        let upgrade = retry_decision(method.to_string(), RetryFailureKind::UpgradeRequired);
        assert!(!upgrade.allowed);
        let unknown = retry_decision(method.to_string(), RetryFailureKind::SessionUnknown);
        assert!(unknown.allowed);
        assert!(unknown.requires_rehandshake);
        assert_eq!(unknown.max_attempts, 1);
    }
}
