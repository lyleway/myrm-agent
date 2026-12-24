"""A local page that reports it has loaded and then never gives control back, and the record of that.

[INPUT]
- support.local_page_lab::LocalPageLab (POS: serves the page and receives the events the page posts back)

[OUTPUT]
- StuckPageLab: the lab; ``url`` is the page, ``is_stuck()`` says whether the page has reported that it is about to loop

[POS]
Pytest-only support of ``tests/e2e/test_browser_recording_stuck_page_chrome_e2e.py``. A few seconds after it loaded, long enough
for the navigation that opened it to return, the page reports with a request and enters the loop only once the lab has answered
it: the agent's browser holds a request back until its route handlers have let it go, and a script that loops right after
sending one never lets them. The page is opened from ``localhost`` while the app's own pages come from ``127.0.0.1``: another
site, which site isolation gives a renderer process of its own, so the loop does not occupy the process of the app's pages.
"""

from __future__ import annotations

from tests.support.local_page_lab import LocalPageLab

# After the load, long enough for the navigation tool to have read the page before the loop starts.
_LOOP_AFTER_MS = 5000

_PAGE = """<!doctype html>
<html lang="en">
<head><meta charset="utf-8"><title>Page that stops answering</title></head>
<body>
<h1>Page that stops answering</h1>
<script>
addEventListener('load', () => setTimeout(() => {
  fetch('/event', {method: 'POST', body: JSON.stringify({kind: 'stuck'})}).then(() => { while (true) {} });
}, __LOOP_AFTER_MS__));
</script>
</body>
</html>
""".replace("__LOOP_AFTER_MS__", str(_LOOP_AFTER_MS))


class StuckPageLab(LocalPageLab):
    """Serves the page for the length of a ``with`` block."""

    def __init__(self) -> None:
        super().__init__(_PAGE)

    @property
    def url(self) -> str:
        """The lab's page under ``localhost``: another site than the app's ``127.0.0.1`` pages."""
        return super().url.replace("127.0.0.1", "localhost", 1)

    def is_stuck(self) -> bool:
        """Whether the page has reported that it is about to loop forever."""
        return bool(self.events_of("stuck"))
