"""Retrieval quality gates of the Wiki toolkit: recall by writing family, refusal and query-path contracts.

Rules for changing a gate or the engine it guards:

- A target metric is paired with a control metric and a change passes only when both hold. A group that gets worse
  turns the gate red and the change is reverted, not rescued by moving a threshold; a threshold moves only for a
  deliberate trade, in the commit that makes it, with its reason.
- A new case is written red first, against the code it is about, and turns green with the change. A case that no
  mutation of the engine turns red tests nothing, so each case is checked against at least one.
- The held-out split is fixed before results are seen and tunes nothing: thresholds are tuned on the development
  split and the held-out split runs once per version.
- No gate measures seconds: a loaded machine stretches wall-clock time several times over, so a cost contract counts
  calls and files read (``test_query_contract``).
"""
