package com.myrmagent.mobile.approval

/** Single foreground/submission gate for every approval action button. */
object ApprovalGate {
    fun enabled(resumed: Boolean, key: String, submitting: Set<String>): Boolean = resumed && key !in submitting
}
