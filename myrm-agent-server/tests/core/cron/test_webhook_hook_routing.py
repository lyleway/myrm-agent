"""Which webhook addresses get an adapter of their own, and what every other address receives.

[INPUT]
- app.core.cron.adapters.channel_delivery::ChannelResultDelivery (POS: the routing a task's webhook address goes through)

[OUTPUT]
- test_each_webhook_address_goes_to_exactly_one_route: Feishu/Lark and WeCom hooks go to their adapter, any other address
  (Slack, DingTalk, an unknown service) to the generic JSON delivery

[POS]
The application half of the ``webhook_url`` sentence in the ``cron_manage`` tool description: the model is told that
Feishu/Lark and WeCom hooks work and hooks that need a ``text`` field (Slack) do not. Only the two adapters send a body
such a bot accepts, so a third adapter changes what the sentence may promise and must change this table with it.
"""

from __future__ import annotations

from unittest.mock import AsyncMock, patch

import pytest
from myrm_agent_harness.toolkits.cron.delivery import WebhookDelivery
from myrm_agent_harness.toolkits.cron.types import CronJob, DeliveryConfig, JobResult, JobType, Schedule, ScheduleKind

from app.core.cron.adapters.channel_delivery import ChannelResultDelivery

_ROUTE_TABLE = [
    pytest.param("https://open.feishu.cn/open-apis/bot/v2/hook/abc", "feishu", id="feishu"),
    pytest.param("https://open.larksuite.com/open-apis/bot/v2/hook/abc", "feishu", id="lark"),
    pytest.param("https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=abc", "wecom", id="wecom"),
    pytest.param("https://hooks.slack.com/services/T000/B000/XXXX", "generic", id="slack"),
    pytest.param("https://oapi.dingtalk.com/robot/send?access_token=abc", "generic", id="dingtalk"),
    pytest.param("https://example.com/hook", "generic", id="unknown service"),
]


def _webhook_job(target: str) -> CronJob:
    return CronJob(
        id="job-1",
        name="daily",
        job_type=JobType.AGENT,
        prompt="brief",
        schedule=Schedule(kind=ScheduleKind.CRON, expr="0 9 * * *"),
        delivery=DeliveryConfig(channel="webhook", target=target),
    )


@pytest.mark.parametrize(("target", "route"), _ROUTE_TABLE)
async def test_each_webhook_address_goes_to_exactly_one_route(target: str, route: str) -> None:
    generic = AsyncMock(spec=WebhookDelivery)
    result = JobResult(success=True, output="the report")
    job = _webhook_job(target)

    with (
        patch("app.core.cron.adapters.channel_delivery.deliver_feishu_bot_webhook", new_callable=AsyncMock) as feishu,
        patch("app.core.cron.adapters.channel_delivery.deliver_wecom_bot_webhook", new_callable=AsyncMock) as wecom,
    ):
        await ChannelResultDelivery(webhook_delivery=generic).deliver(job, result)

    awaited = {"feishu": feishu.await_count, "wecom": wecom.await_count, "generic": generic.deliver.await_count}
    assert awaited == {name: int(name == route) for name in awaited}
