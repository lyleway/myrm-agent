"""A local page for live browser E2E tests, and the record of what its controls did.

[INPUT]
- support.local_page_lab::LocalPageLab (POS: serves the page and records the events it posts back)

[OUTPUT]
- BrowserRefLab: the lab page with a name field and three identical-looking rows; ``events_of("save")`` and
  ``events_of("remove")`` are what the page's own scripts reported about the controls the browser hit

[POS]
Server pytest-only support of the live native-ref tests: ``tests/api/agent/test_browser_native_refs_live_api_e2e.py`` and
``tests/e2e/test_browser_native_refs_approval_chrome_e2e.py``. The page has a name field with a save button and three rows
whose buttons all read "Remove", so only an element ref (never a role and name) tells the rows apart; the page reports
which control was really hit, which is what the tests trust instead of the model's words.
"""

from __future__ import annotations

from tests.support.local_page_lab import LocalPageLab

ROW_NAMES = ("Alpha", "Beta", "Gamma")

_PAGE = """<!doctype html>
<html lang="en">
<head><meta charset="utf-8"><title>Native Ref Lab</title></head>
<body>
<h1>Native Ref Lab</h1>
<label for="name">Your name</label>
<input id="name" type="text">
<button id="save" type="button">Save name</button>
<p>Greeting: <output id="greeting">(none)</output></p>
<ul id="rows">
  <li data-row="Alpha"><span>Alpha</span> <button type="button">Remove</button></li>
  <li data-row="Beta"><span>Beta</span> <button type="button">Remove</button></li>
  <li data-row="Gamma"><span>Gamma</span> <button type="button">Remove</button></li>
</ul>
<script>
const report = (event) => fetch('/event', {
  method: 'POST',
  headers: {'Content-Type': 'application/json'},
  body: JSON.stringify(event),
});
document.getElementById('save').addEventListener('click', () => {
  const name = document.getElementById('name').value;
  document.getElementById('greeting').textContent = 'Hello, ' + name;
  report({kind: 'save', name});
});
document.querySelectorAll('#rows li').forEach((row) => {
  row.querySelector('button').addEventListener('click', () => {
    report({kind: 'remove', row: row.dataset.row});
    row.remove();
  });
});
</script>
</body>
</html>
"""


class BrowserRefLab(LocalPageLab):
    """Serves the lab page for the length of a ``with`` block."""

    def __init__(self) -> None:
        super().__init__(_PAGE)
