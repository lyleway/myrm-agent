package com.myrmagent.mobile.session

import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

class SseEventParserTest {
    @Test
    fun parsesCatchupSnapshotProgressAndTextDelta() {
        val block =
            """data: {"type":"catchup_snapshot","messageId":"m-live","data":{"content":"partial","progress_steps":[{"step_key":"s-1","tool_name":"bash","status":"running","items":[{"text":"running bash"}]}]}}"""
        val parsed = SseEventParser.parse(block)
        assertTrue(parsed is ParsedSseEvent.Snapshot)
        parsed as ParsedSseEvent.Snapshot
        assertEquals("partial", parsed.content)
        val progress = parsed.progress.single()
        assertEquals("s-1", progress.id)
        assertEquals("bash", progress.label)
        assertEquals("running", progress.status)
        assertEquals("running bash", progress.detail)

        val delta = SseEventParser.parse("""data: {"type":"message","data":" next"}""")
        assertTrue(delta is ParsedSseEvent.Summary)
        delta as ParsedSseEvent.Summary
        assertEquals("text", delta.type)
        assertEquals(" next", delta.text)
    }

    @Test
    fun parsesTerminationToolProgressAndErrors() {
        assertEquals(ParsedSseEvent.MessageEnd, SseEventParser.parse("""data: {"type":"message_end"}"""))
        assertEquals(ParsedSseEvent.Cancelled, SseEventParser.parse("""data: {"type":"cancelled"}"""))
        assertEquals(ParsedSseEvent.Cancelled, SseEventParser.parse("""data: {"type":"agent_cancelled","data":{"reason":"user_cancelled"}}"""))

        val started =
            SseEventParser.parse("""data: {"type":"tool_start","tool_name":"bash","tool_call_id":"call-1"}""")
        assertTrue(started is ParsedSseEvent.ToolProgress)
        started as ParsedSseEvent.ToolProgress
        assertEquals("call-1", started.id)
        assertEquals("bash", started.label)
        assertEquals("running", started.status)

        val failed =
            SseEventParser.parse("""data: {"type":"tool_failure","tool_name":"bash","tool_call_id":"call-1","error":"boom"}""")
        assertTrue(failed is ParsedSseEvent.ToolProgress)
        failed as ParsedSseEvent.ToolProgress
        assertEquals("failed", failed.status)
        assertEquals("boom", failed.detail)

        val error = SseEventParser.parse("""data: {"type":"error","error":"turn exploded"}""")
        assertTrue(error is ParsedSseEvent.Error)
        assertEquals("turn exploded", (error as ParsedSseEvent.Error).message)
        assertEquals(ParsedSseEvent.Ignore, SseEventParser.parse(": heartbeat"))
    }
}
