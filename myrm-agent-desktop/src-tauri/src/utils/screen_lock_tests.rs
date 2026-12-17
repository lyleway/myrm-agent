//! Unit tests for the platform-independent lock request outcome mappings in `screen_lock`.

use std::io::{Error, ErrorKind};

use super::{lock_workstation_outcome, loginctl_lock_outcome, ScreenLockError};

fn failure_message(outcome: Result<(), ScreenLockError>) -> String {
    match outcome {
        Err(ScreenLockError::OperationFailed(message)) => message,
        other => panic!("expected OperationFailed, got {other:?}"),
    }
}

#[test]
fn accepted_workstation_lock_request_is_ok() {
    assert!(lock_workstation_outcome(1, 0).is_ok());
}

#[test]
fn refused_workstation_lock_request_is_a_visible_failure() {
    let message = failure_message(lock_workstation_outcome(0, 1314));
    assert!(message.contains("1314"), "message: {message}");
}

#[test]
fn accepted_loginctl_lock_request_is_ok() {
    assert!(loginctl_lock_outcome(Ok((Some(0), String::new()))).is_ok());
}

#[test]
fn loginctl_non_zero_exit_reports_the_code_and_its_stderr() {
    let ran = Ok((Some(1), "Failed to lock session: no session\n".to_string()));
    let message = failure_message(loginctl_lock_outcome(ran));
    assert!(message.contains("code 1"), "message: {message}");
    assert!(
        message.ends_with("Failed to lock session: no session"),
        "stderr is trimmed into the message: {message}"
    );
}

#[test]
fn loginctl_killed_by_a_signal_is_a_visible_failure() {
    let message = failure_message(loginctl_lock_outcome(Ok((None, String::new()))));
    assert!(message.contains("signal"), "message: {message}");
}

#[test]
fn loginctl_that_cannot_run_reports_why() {
    let ran = Err(Error::new(ErrorKind::NotFound, "loginctl not found"));
    let message = failure_message(loginctl_lock_outcome(ran));
    assert!(message.contains("could not run"), "message: {message}");
    assert!(message.contains("loginctl not found"), "message: {message}");
}
