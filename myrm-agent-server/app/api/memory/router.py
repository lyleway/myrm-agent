"""Memory API router

Main router that aggregates all memory-related endpoints.
"""

import logging

from fastapi import APIRouter

from app.api.memory import onboarding
from app.api.memory.ephemeral_delta_router import (
    router as ephemeral_delta_router,
)
from app.api.memory.follow_ups import router as follow_ups_router
from app.api.memory.migration_readiness_seed import (
    router as migration_readiness_fixture_router,
)
from app.api.memory.operations import (
    archive_restore,
    backup,
    backup_remote,
    cognitive_clock_console,
    command_center,
    command_center_consolidation,
    command_center_diagnostics,
    conflicts,
    crud,
    domain_mesh,
    evidence_playback,
    external_transcripts,
    guardian,
    head_probe,
    import_rollback_preview,
    memory_graph,
    pending,
    reindex,
    tool_guidance,
    working_state,
)
from app.api.memory.operations.shared_context import (
    shared_context_health,
    shared_context_history,
    shared_contexts,
)
from app.api.memory.private_notebook_router import (
    router as private_notebook_router,
)
from app.api.memory.profile_notes_router import router as profile_notes_router
from app.api.memory.score_honesty_router import (
    router as score_honesty_router,
)
from app.api.memory.test_seed import router as memory_test_seed_router
from app.api.memory.two_layer_dialectic_router import (
    router as two_layer_dialectic_router,
)
from app.config.deploy_mode import is_local_mode
from app.config.settings import settings

logger = logging.getLogger(__name__)

router = APIRouter()

# Only the Labs panels call these (command center, engine consoles, archive restore, tool guidance, profile notes,
# first-encounter onboarding, ephemeral delta, cognitive clock status and T1 trigger, import rollback preview); nothing
# in the default UI does. They sit ahead of crud, whose PUT /{memory_type}/{memory_id} would otherwise take
# PUT /profile-notes/contents.
if settings.memory_labs_enabled:
    router.include_router(command_center.router, tags=["memory-command-center"])
    router.include_router(command_center_consolidation.router, tags=["memory-command-center"])
    router.include_router(command_center_diagnostics.router, tags=["memory-command-center"])
    router.include_router(archive_restore.router, tags=["memory-archive-restore"])
    router.include_router(tool_guidance.router, tags=["memory-tool-guidance"])
    router.include_router(profile_notes_router, tags=["memory-profile-notes"])
    router.include_router(onboarding.router, tags=["memory-onboarding-insight"])
    router.include_router(ephemeral_delta_router, tags=["memory-ephemeral-delta"])
    router.include_router(cognitive_clock_console.router, tags=["memory-guardian"])
    router.include_router(import_rollback_preview.router, tags=["memory-crud"])
    router.include_router(private_notebook_router, tags=["memory-private-notebook"])
    router.include_router(two_layer_dialectic_router, tags=["memory-two-layer-dialectic"])
    router.include_router(score_honesty_router, tags=["memory-score-honesty"])

# The Journey graph tab and the memory card evidence drawer call these two under the command-center prefix,
# so they are not Labs-only.
router.include_router(memory_graph.router, tags=["memory-graph"])
router.include_router(evidence_playback.router, tags=["memory-evidence"])
router.include_router(pending.router, tags=["memory-pending"])
router.include_router(conflicts.router, tags=["memory-conflicts"])
router.include_router(shared_context_health.router, tags=["memory-shared-contexts"])
router.include_router(shared_contexts.router, tags=["memory-shared-contexts"])
router.include_router(shared_context_history.router, tags=["memory-shared-contexts"])
router.include_router(guardian.router, tags=["memory-guardian"])
router.include_router(working_state.router, tags=["memory-working-state"])
router.include_router(crud.router, tags=["memory-crud"])
router.include_router(head_probe.router, tags=["memory-head"])
router.include_router(backup.router, tags=["memory-backup"])
router.include_router(backup_remote.router, tags=["memory-backup-remote"])
router.include_router(reindex.router, tags=["memory-reindex"])
router.include_router(external_transcripts.router, tags=["memory-external-transcripts"])
router.include_router(domain_mesh.router, tags=["memory-domain-mesh"])
router.include_router(follow_ups_router, tags=["memory-follow-ups"])
if is_local_mode():
    router.include_router(migration_readiness_fixture_router, tags=["memory-test-fixtures"])
    router.include_router(memory_test_seed_router, tags=["memory-test-fixtures"])
