package com.myrmagent.mobile.approval

import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class ApprovalGateTest {
    @Test
    fun approvalControlsRequireResumedForegroundAndNoInFlightSubmission() {
        assertTrue(ApprovalGate.enabled(resumed = true, key = "batch-1", submitting = emptySet()))
        assertFalse(ApprovalGate.enabled(resumed = false, key = "batch-1", submitting = emptySet()))
        assertFalse(ApprovalGate.enabled(resumed = true, key = "batch-1", submitting = setOf("batch-1")))
        assertTrue(ApprovalGate.enabled(resumed = true, key = "external:ap-1", submitting = setOf("batch-1")))
        assertFalse(ApprovalGate.enabled(resumed = true, key = "external:ap-1", submitting = setOf("external:ap-1")))
    }
}
