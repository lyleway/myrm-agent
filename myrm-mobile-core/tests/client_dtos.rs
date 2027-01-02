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

fn approval_event(actions: &[(&str, &str, &str)], reviews: &[&str], batch_size: u32) -> String {
    let actions_json = actions
        .iter()
        .map(|(name, command, extra)| {
            format!(
                r#"{{"action":"{name}","args":{{"command":"{command}"}},"description":"desc {command}"{extra}}}"#
            )
        })
        .collect::<Vec<_>>()
        .join(",");
    let payload = format!(
        r#"{{"type":"tool_approval_request","interruptId":"int-1","data":{{"actionRequests":[{actions_json}],"reviewConfigs":[{reviews_join}],"extensions":{{"timeout":{{"seconds":300,"expiresAt":1800000300,"behavior":"deny"}},"approval":{{"requestId":"req-base","sessionKey":"s","batchSize":{batch_size}}},"displayMode":"handover"}}}}}}"#,
        reviews_join = reviews.join(","),
    );
    format!("data: {payload}\n\n")
}

#[test]
fn tool_approval_event_parses_whole_batch_and_pairs_flags_by_index() {
    let payload = r#"{"type":"tool_approval_request","interruptId":"int-1","data":{"actionRequests":[{"action":"bash_code_execute_tool","args":{"command":"ls"},"description":"run shell","domains":["example.test"],"reasonCode":"bash_risk","reasonSubject":"ls"}],"reviewConfigs":[{"allowedDecisions":["approve","reject","edit"],"domainApproval":true,"smartDenied":true,"hideAllowAlways":true,"heldForPerson":true,"isSpend":true,"spendAmount":12.5,"spendCurrency":"USD","actionDigest":"digest-1","requiresDualInsurance":true}],"extensions":{"timeout":{"seconds":300,"expiresAt":1800000300,"behavior":"deny"},"approval":{"requestId":"req-1","sessionKey":"s","batchSize":1},"displayMode":"handover"}}}"#;
    let approval = parse_tool_approval_event(format!("data: {payload}\n\n"))
        .unwrap()
        .expect("approval event");
    assert_eq!(approval.request_id, "req-1");
    assert_eq!(approval.interrupt_id.as_deref(), Some("int-1"));
    assert_eq!(approval.timeout_seconds, Some(300));
    assert_eq!(approval.expires_at, Some(1_800_000_300));
    assert_eq!(approval.timeout_behavior, TimeoutBehavior::Deny);
    assert_eq!(approval.display_mode, DisplayMode::Handover);
    assert_eq!(approval.batch_size, 1);
    assert_eq!(approval.items.len(), 1);
    let item = &approval.items[0];
    assert_eq!(item.index, 0);
    assert_eq!(item.request_id, "req-1");
    assert_eq!(item.tool_name, "bash_code_execute_tool");
    assert_eq!(item.description, "run shell");
    assert_eq!(item.domains, vec!["example.test"]);
    assert_eq!(item.allowed_decisions, vec!["approve", "reject", "edit"]);
    assert_eq!(item.reason_code.as_deref(), Some("bash_risk"));
    assert_eq!(item.reason_subject.as_deref(), Some("ls"));
    assert!(item.held_for_person);
    assert!(item.smart_denied);
    assert!(item.hide_allow_always);
    assert!(item.is_spend);
    assert_eq!(item.spend_amount.as_deref(), Some("12.5"));
    assert_eq!(item.spend_currency.as_deref(), Some("USD"));
    assert_eq!(item.action_digest.as_deref(), Some("digest-1"));
    assert!(item.domain_approval);
    assert!(item.requires_dual_insurance);
    let args: serde_json::Value = serde_json::from_str(&item.args_json).unwrap();
    assert_eq!(args["command"], "ls");
}

#[test]
fn tool_approval_event_keeps_every_item_in_a_multi_tool_batch() {
    let actions = [
        ("read_file", "cat a", r#","domains":["a.test"]"#),
        (
            "write_file",
            "rm -rf b",
            r#","irreversibleDestructive":true"#,
        ),
        ("send_message", "post c", r#","sociallyIrreversible":true"#),
    ];
    let reviews = [
        r#"{"allowedDecisions":["approve","reject"],"domainApproval":true}"#,
        r#"{"allowedDecisions":["approve","reject"],"heldForPerson":true,"irreversibleDestructive":true,"hideAllowAlways":true}"#,
        r#"{"allowedDecisions":["approve","reject"],"sociallyIrreversible":true,"smartDenied":true,"isSpend":true,"spendAmount":"9.99","spendCurrency":"CNY","actionDigest":"digest-3"}"#,
    ];
    let payload = approval_event(&actions, &reviews, 3);
    let batch = parse_tool_approval_event(payload)
        .unwrap()
        .expect("batch approval");
    assert_eq!(batch.request_id, "req-base");
    assert_eq!(batch.batch_size, 3);
    assert_eq!(batch.items.len(), 3);
    assert_eq!(
        batch
            .items
            .iter()
            .map(|item| item.index)
            .collect::<Vec<_>>(),
        vec![0, 1, 2]
    );
    assert_eq!(
        batch
            .items
            .iter()
            .map(|item| item.request_id.as_str())
            .collect::<Vec<_>>(),
        vec!["req-base_0", "req-base_1", "req-base_2"]
    );
    assert_eq!(batch.items[0].tool_name, "read_file");
    assert!(batch.items[0].domain_approval);
    assert!(!batch.items[0].held_for_person);
    assert!(!batch.items[0].irreversible_destructive);
    assert!(!batch.items[0].socially_irreversible);
    assert_eq!(batch.items[1].tool_name, "write_file");
    assert!(batch.items[1].held_for_person);
    assert!(batch.items[1].irreversible_destructive);
    assert!(!batch.items[1].socially_irreversible);
    assert_eq!(batch.items[2].tool_name, "send_message");
    assert!(batch.items[2].socially_irreversible);
    assert!(batch.items[2].smart_denied);
    assert!(batch.items[2].is_spend);
    assert_eq!(batch.items[2].spend_amount.as_deref(), Some("9.99"));
    assert_eq!(batch.items[2].action_digest.as_deref(), Some("digest-3"));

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
    assert!(parse_tool_approval_event(approval_event(&actions[..2], &reviews[..1], 2)).is_err());
    assert!(parse_tool_approval_event(approval_event(&actions[..2], &reviews[..2], 3)).is_err());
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
        let unknown = retry_decision(method.to_string(), RetryFailureKind::SessionUnknown);
        assert!(unknown.allowed);
        assert!(unknown.requires_rehandshake);
        assert_eq!(unknown.max_attempts, 1);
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
        let unknown = retry_decision(method.to_string(), RetryFailureKind::SessionUnknown);
        assert!(
            !unknown.allowed,
            "write {method} must not auto-replay on unaudited plaintext 409"
        );
        assert!(unknown.requires_rehandshake);
        assert_eq!(unknown.max_attempts, 0);
        let ordinary = retry_decision(method.to_string(), RetryFailureKind::OrdinaryConflict);
        assert!(!ordinary.allowed);
        assert_eq!(ordinary.max_attempts, 0);
        let upgrade = retry_decision(method.to_string(), RetryFailureKind::UpgradeRequired);
        assert!(!upgrade.allowed);
    }
    let ordinary = retry_decision("GET".to_string(), RetryFailureKind::OrdinaryConflict);
    assert!(!ordinary.allowed);
}
