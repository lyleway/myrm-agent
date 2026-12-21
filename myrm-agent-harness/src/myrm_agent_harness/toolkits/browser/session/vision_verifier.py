"""Vision Verifier component for Action-Verification Fusion.

[INPUT]
- langchain_core.language_models::BaseChatModel (POS: Vision LLM instance)
- patchright.async_api::Page (POS: Browser page)
- diff.fast_comparator::FastComparator (POS: dHash comparator)
- utils.chat_utils::extract_answer_text (POS: LLM response text extraction)
- utils.page_screenshot::capture_page_screenshot (POS: the time-bounded single exit to page screenshots; masks password fields)

[OUTPUT]
- VisionVerifier: Component that executes the 3-layer verification funnel.

[POS]
Implements the 3-layer funnel for verifying browser actions:
1. DOM Mutation Check (via page state or skipped if not available)
2. dHash Check (a near-identical screen ends the funnel before the LLM is paid for, as inconclusive and asking for a
   fresh snapshot: the hash cannot see small changes, so it never calls the action failed)
3. Vision LLM Check (scores 1-5 and provides reasoning)
"""

from __future__ import annotations

import base64
import contextlib
import logging
from typing import TYPE_CHECKING

from ..diff.fast_comparator import FastComparator
from ..utils.page_screenshot import ATTACHED_BUDGET_S, capture_page_screenshot

if TYPE_CHECKING:
    from langchain_core.language_models import BaseChatModel
    from patchright.async_api import Page

logger = logging.getLogger(__name__)

# dHash similarity from which the screen counts as unchanged; a small change on a large page stays above it.
_UNCHANGED_SIMILARITY = 0.99
_INCONCLUSIVE = (
    "Verification inconclusive (Layer 2): the screen looks unchanged, but this check cannot see small changes. "
    "Take a fresh snapshot to see whether the action worked before repeating it."
)


class VisionVerifier:
    """3-Layer Vision Verifier for browser actions."""

    def __init__(self, llm: BaseChatModel | None = None) -> None:
        """Initialize VisionVerifier.

        Args:
            llm: Vision-capable LLM instance (e.g., gpt-4o-mini). If None, Layer 3 is disabled.
        """
        self._llm = llm
        self._comparator = FastComparator()

    async def verify_action(
        self,
        page: Page,
        baseline_screenshot: bytes,
        verify_goal: str,
    ) -> tuple[bool, str]:
        """Run the 3-layer verification funnel.

        Args:
            page: The current browser page.
            baseline_screenshot: Screenshot taken *before* the action.
            verify_goal: The user-defined goal to verify.

        Returns:
            (success, message): Tuple indicating if verification passed, and the reasoning/message.
        """
        # Layer 1: DOM Mutation Check (Optional, omitted here for simplicity as dHash covers visual changes)

        # Take new screenshot
        try:
            new_screenshot = await capture_page_screenshot(page, budget_s=ATTACHED_BUDGET_S)
        except Exception as e:
            return False, f"Verification failed: Could not take new screenshot ({e})"

        # Layer 2: dHash Check. It stops a near-identical screen before the model is paid for, but it cannot call that
        # a failure: the hash misses small changes (one deleted row of a long table), and a "failed" the agent trusts
        # makes it repeat an action that worked.
        b64_baseline = base64.b64encode(baseline_screenshot).decode("utf-8")
        b64_new = base64.b64encode(new_screenshot).decode("utf-8")
        try:
            if self._comparator.compare(b64_baseline, b64_new).similarity >= _UNCHANGED_SIMILARITY:
                return False, _INCONCLUSIVE
        except Exception as e:
            logger.warning("dHash comparison failed, falling back to Vision LLM: %s", e)

        # Layer 3: Vision LLM Check
        if self._llm is None:
            return True, "Action executed. (Vision verification skipped: No Vision LLM configured)."

        try:
            prompt = (
                f"You are a visual QA agent verifying a browser automation step.\n"
                f"Goal to verify: '{verify_goal}'\n\n"
                f"Look at the provided screenshot of the browser after the action was taken.\n"
                f"Did the action succeed in achieving the goal? Is the page in the expected state?\n"
                f"Score 1 to 5 (1=completely failed/blocked, 5=perfectly achieved).\n"
                f"Provide your response in exactly this format:\n"
                f"SCORE: <number>\n"
                f"REASON: <one sentence explanation>"
            )

            from langchain_core.messages import HumanMessage

            message = HumanMessage(
                content=[
                    {"type": "text", "text": prompt},
                    {
                        "type": "image_url",
                        "image_url": {"url": f"data:image/png;base64,{b64_new}"},
                    },
                ]
            )

            response = await self._llm.ainvoke([message])
            # Compatible with Anthropic content blocks / reasoning models returning empty content
            # Deferred: chat_utils imports langchain_core, which a bare browser import must not load.
            from myrm_agent_harness.utils.chat_utils import extract_answer_text

            content = extract_answer_text(response)

            # Parse SCORE and REASON
            score = 1  # Default to 1 (fail) if format is invalid
            reason = content
            for line in content.split("\n"):
                if line.startswith("SCORE:"):
                    with contextlib.suppress(ValueError):
                        score = int(line.replace("SCORE:", "").strip())
                elif line.startswith("REASON:"):
                    reason = line.replace("REASON:", "").strip()

            if score < 4:
                return False, f"Verification failed (Score {score}/5): {reason}"
            else:
                return True, f"Verification passed (Score {score}/5): {reason}"

        except Exception as e:
            return False, f"Verification failed (Layer 3 Error): Vision LLM call failed ({e})"
