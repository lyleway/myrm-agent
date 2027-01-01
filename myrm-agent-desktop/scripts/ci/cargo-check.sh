#!/usr/bin/env bash
# Desktop Rust compile gate: cargo check → platform-neutral unit tests.
set -euo pipefail

DESKTOP_ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
TAURI_DIR="$DESKTOP_ROOT/src-tauri"

# This gate compiles and unit-tests the shell, it does not bundle. Dropping the declared resources keeps it
# independent of the sidecar tree and the frontend build, which dedicated CI jobs produce.
export TAURI_CONFIG='{"bundle":{"resources":[]}}'

cd "$TAURI_DIR"
cargo check --locked
# Multiple libtest filters are OR-ed:
#   config::tests                      settings persistence
#   commands::privacy_curtain          curtain state file bridge and the watcher decision table
#                                      (incl. the unlock-lease level rule)
#   commands::visual_approval_overlay  overlay geometry, window labels and page rendering
#   commands::pet_surface              pet overlay page address on the product origin
#   commands::session_window           session window page address on the product origin
#   utils::protocol_page               custom-protocol page primitives
#   runtime::product_origin            product page origin and URL building
#   runtime::sidecar_path              sidecar entry-point lookup in the bundled resource folder
#   utils::process_tree                the force-kill takes every descendant of the target with it
#                                      (real process tree on POSIX, process-table parsing)
#   app::chain                         shipped tauri.conf.json is accepted by every plugin (in-process
#                                      boot with the real context) and the shell-open link scope
#   ipc_security::acl_tests            window x origin x command ACL contract (in-process, real
#                                      ACL manifests) and its agreement with the app-level gate
#   ipc_security::tests::build_manifest_commands_are_covered_by_policy / command_registry
#                                      every registered command has a sender policy, no duplicates
#   app::setup                         which windows the app-level window policy governs
#   app::main_window                   main window release/restore lifecycle, same-origin route restore and draft-save fallback
#   runtime::local_service             verified local managed service identity / three-state probe
#   runtime::static_server             SPA serving, runtime backend-port injection and path policy
#   runtime::survivor_diag             survivor diagnosis, managed-service protection and command detection
#   runtime::python_backend_stop       desktop-owned child shutdown boundaries and actual backend port
#   app::autostart                     which builds write the OS login item (a development build never does)
#   utils::data_dir                    which data directory the backend, the migration and the recovery
#                                      commands share (a development build never defaults to ~/.myrm)
#   commands::recovery                 the crash-recovery export copies the server's data.db with its WAL/SHM
#   utils::screen_lock::tests          how a refused or failed OS lock request (Windows LockWorkStation,
#                                      Linux loginctl) becomes a visible error; the mapping is
#                                      platform-neutral, so the refusal cases run on every host
cargo test --locked -- config::tests commands::privacy_curtain commands::visual_approval_overlay \
  commands::pet_surface commands::session_window utils::protocol_page runtime::product_origin \
  runtime::sidecar_path utils::process_tree app::chain ipc_security::acl_tests \
  ipc_security::tests::build_manifest_commands_are_covered_by_policy \
  ipc_security::tests::command_registry app::setup app::main_window runtime::local_service \
  runtime::static_server runtime::survivor_diag runtime::python_backend_stop app::autostart utils::data_dir \
  commands::recovery utils::screen_lock::tests --nocapture

echo "[desktop-cargo-check] OK"
