"""One-shot page-load performance collection for a loaded page.

[INPUT]
- patchright.async_api::Page (POS: fully loaded page instance)

[OUTPUT]
- rate_metric: value -> official rating bucket ("good"/"needs-improvement"/"poor"/"")
- WebVitalsReport: dataclass holding raw values, ratings, failed stylesheets, resources, suggestions, text
- WebVitalsCollector: one-shot collector (evaluate -> parse -> grade -> suggest)
- build_suggestions: derive actionable fix suggestions from measured values

[POS]
Reads the LCP candidates, NavigationTiming (FCP/TTFB) and ResourceTiming in a single ``page.evaluate`` round-trip.
The LCP observer lives only for that evaluation, so nothing stays resident on the page. Only metrics that describe the
page load are reported (LCP, FCP, TTFB): layout shift and input delay accumulate over the whole session, so a one-off
snapshot cannot measure them honestly and they are left out. Ratings follow the official Core Web Vitals thresholds;
values are real-world measurements of the current environment, never lab-simulated, which the report states
explicitly. The injected script is a static, self-contained string: the page is only read, never mutated.
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from patchright.async_api import Page

logger = logging.getLogger(__name__)

_MAX_RESOURCES = 8
_RETRY_WAIT_S = 1.0

# Official Core Web Vitals thresholds (good / needs-improvement boundary pairs), plus the FCP and TTFB ones.
_LCP_THRESHOLDS = (2500, 4000)
_FCP_THRESHOLDS = (1800, 3000)
_TTFB_THRESHOLDS = (800, 1800)

_COLLECT_JS = r"""
() => new Promise((resolve) => {
  const out = { ttfb: null, fcp: null, lcp: null, lcpUrl: null, failedStylesheets: [], resources: [] };
  let resolved = false;
  let lcpObserver = null;
  const finish = () => {
    if (resolved) return;
    resolved = true;
    if (lcpObserver) lcpObserver.disconnect();
    try {
      // Resource Timing hides the status of cross-origin responses fetched without CORS, so those failures are not
      // flagged; every <link> stylesheet on a same-origin or CORS-enabled URL that answered with an HTTP error is.
      const stylesheets = new Set([...document.querySelectorAll('link[rel~="stylesheet"][href]')].map(l => l.href));
      const entries = performance.getEntriesByType('resource');
      const isFailedStylesheet = e => stylesheets.has(e.name) && e.responseStatus >= 400;
      out.failedStylesheets = entries.filter(isFailedStylesheet).slice(0, __MAX_RESOURCES__)
        .map(e => ({ name: e.name, status: e.responseStatus }));
      out.resources = entries.filter(e => !isFailedStylesheet(e))
        .sort((a, b) => (b.duration || 0) - (a.duration || 0))
        .slice(0, __MAX_RESOURCES__)
        .map(e => ({
          name: e.name, duration: Math.round(e.duration || 0), size: e.transferSize || 0, type: e.initiatorType || ''
        }));
    } catch (e) {}
    resolve(out);
  };
  try {
    const nav = performance.getEntriesByType('navigation')[0];
    if (nav) out.ttfb = Math.round(nav.responseStart);
  } catch (e) {}
  try {
    const paint = performance.getEntriesByType('paint').find(e => e.name === 'first-contentful-paint');
    if (paint) out.fcp = Math.round(paint.startTime);
  } catch (e) {}
  try {
    // LCP candidates are reported as they are painted, which can land just after the snapshot starts. The buffered
    // observer and the settle window below capture a candidate painted during that window.
    lcpObserver = new PerformanceObserver((list) => {
      const entries = list.getEntries();
      if (entries.length) {
        const last = entries[entries.length - 1];
        out.lcp = Math.round(last.startTime);
        out.lcpUrl = last.url || null;
      }
    });
    lcpObserver.observe({ type: 'largest-contentful-paint', buffered: true });
  } catch (e) {}
  // Buffered observers deliver their entries in a task after observe(); the timer lets that delivery finish first.
  setTimeout(finish, 120);
})
""".replace("__MAX_RESOURCES__", str(_MAX_RESOURCES))


def rate_metric(value: float | None, thresholds: tuple[float, float]) -> str:
    """Map a metric value to its official rating bucket.

    Args:
        value: Raw metric value in milliseconds. None maps to the empty string
            (metric not measurable yet).
        thresholds: (good_upper, needs_improvement_upper) boundary pair.

    Returns:
        "good", "needs-improvement", "poor", or "" when value is None.
    """
    if value is None:
        return ""
    good_upper, ni_upper = thresholds
    if value <= good_upper:
        return "good"
    if value <= ni_upper:
        return "needs-improvement"
    return "poor"


@dataclass(frozen=True, slots=True)
class WebVitalsReport:
    """Collected readings for one page with ratings and actionable suggestions.

    Attributes:
        url: Page URL at collection time.
        lcp_ms: Largest Contentful Paint in ms, or None if not determinable.
        lcp_url: URL of the largest contentful resource (when reported).
        fcp_ms: First Contentful Paint in ms, or None.
        ttfb_ms: Time To First Byte in ms, or None.
        failed_stylesheets: Stylesheets answered with an HTTP error (name, status).
        resources: Slowest resources by duration (name, duration ms, transfer bytes, type).
        suggestions: Actionable fix suggestions derived from the readings.
    """

    url: str
    lcp_ms: int | None = None
    lcp_url: str | None = None
    fcp_ms: int | None = None
    ttfb_ms: int | None = None
    failed_stylesheets: list[dict[str, object]] = field(default_factory=list)
    resources: list[dict[str, object]] = field(default_factory=list)
    suggestions: list[str] = field(default_factory=list)

    def to_text(self) -> str:
        """Render the report as a compact text block for the agent."""
        lines = [f"Web Vitals for {self.url} (measured in the current network environment)"]
        for label, value, thresholds in (
            ("LCP", self.lcp_ms, _LCP_THRESHOLDS),
            ("FCP", self.fcp_ms, _FCP_THRESHOLDS),
            ("TTFB", self.ttfb_ms, _TTFB_THRESHOLDS),
        ):
            if value is None:
                lines.append(f"{label}  not available")
            else:
                lines.append(f"{label}  {value}ms  {rate_metric(value, thresholds)}")

        if self.failed_stylesheets:
            lines.append("Failed stylesheets:")
            for sheet in self.failed_stylesheets:
                lines.append(f"  - {_truncate_url(str(sheet.get('name', '')))} — HTTP {sheet.get('status', '')}")
        if self.resources:
            lines.append("Resources:")
            for res in self.resources:
                name = _truncate_url(str(res.get("name", "")))
                duration = res.get("duration", 0)
                res_type = res.get("type", "")
                size = res.get("size", 0)
                lines.append(f"  - {name} — {duration}ms ({res_type}{', ' + str(size) + 'B' if size else ''})")
        if self.suggestions:
            lines.append("Suggestions:")
            for suggestion in self.suggestions:
                lines.append(f"  - {suggestion}")
        return "\n".join(lines)


class WebVitalsCollector:
    """One-shot page-load collector bound to no persistent state."""

    async def collect(self, page: Page, url: str) -> WebVitalsReport:
        """Collect and grade the readings for the given loaded page.

        Retries once after a short wait when LCP has not been finalized yet
        (SPA navigations can settle the largest paint late).

        Args:
            page: Loaded page to measure.
            url: Page URL to attach to the report.

        Returns:
            A fully parsed WebVitalsReport; failures degrade to an empty report
            with a descriptive suggestion instead of raising.
        """
        raw = await self._collect_once(page)
        if raw and raw.get("lcp") is None:
            await asyncio.sleep(_RETRY_WAIT_S)
            # A failed retry keeps the first snapshot: its TTFB, FCP and resources are still valid.
            raw = await self._collect_once(page) or raw

        report = self._build_report(raw, url)
        return replace(report, suggestions=build_suggestions(report))

    async def _collect_once(self, page: Page) -> dict[str, object]:
        try:
            result = await page.evaluate(_COLLECT_JS)
        except Exception as exc:
            logger.warning("Web Vitals collection failed (page context unavailable): %s", exc)
            return {}
        if not isinstance(result, dict):
            logger.warning("Web Vitals collection returned unexpected payload: %r", result)
            return {}
        return result

    @staticmethod
    def _build_report(raw: dict[str, object], url: str) -> WebVitalsReport:
        return WebVitalsReport(
            url=url,
            lcp_ms=_as_int(raw.get("lcp")),
            lcp_url=_as_str(raw.get("lcpUrl")),
            fcp_ms=_as_int(raw.get("fcp")),
            ttfb_ms=_as_int(raw.get("ttfb")),
            failed_stylesheets=_named_entries(raw.get("failedStylesheets")),
            resources=_named_entries(raw.get("resources")),
        )


def build_suggestions(report: WebVitalsReport) -> list[str]:
    """Derive actionable suggestions from the measured values (Lighthouse-style
    attribution: numbers without a fix are not useful to the user)."""
    suggestions: list[str] = []

    lcp_poor = report.lcp_ms is not None and rate_metric(report.lcp_ms, _LCP_THRESHOLDS) in (
        "needs-improvement",
        "poor",
    )
    if lcp_poor:
        if report.lcp_url:
            suggestions.append(
                f"LCP is driven by {_truncate_url(report.lcp_url)} — compress it, lazy-load "
                "below-the-fold content, or preload the critical image/font."
            )
        else:
            suggestions.append(
                "Slow LCP without an attributable resource — optimize the initial render "
                "path: inline critical CSS and remove render-blocking scripts."
            )
    if report.ttfb_ms is not None and rate_metric(report.ttfb_ms, _TTFB_THRESHOLDS) in (
        "needs-improvement",
        "poor",
    ):
        suggestions.append("High TTFB — enable CDN caching and server-side response caching to cut first-byte latency.")
    return suggestions


def _as_int(value: object) -> int | None:
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return int(value)
    return None


def _as_str(value: object) -> str | None:
    return value if isinstance(value, str) and value else None


def _named_entries(value: object) -> list[dict[str, object]]:
    if not isinstance(value, list):
        return []
    return [item for item in value if isinstance(item, dict) and "name" in item]


def _truncate_url(url: str, max_len: int = 200) -> str:
    """Keep URLs readable in the report without blowing up the token budget."""
    return url if len(url) <= max_len else url[: max_len - 1] + "…"
