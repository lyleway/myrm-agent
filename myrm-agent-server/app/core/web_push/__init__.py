"""Web Push (VAPID) and native mobile push notification module.

[OUTPUT]
- WebPushService: VAPID key management, subscription CRUD, push sending
- BroadcastResult: what one broadcast reached, with a reason for every subscription it missed
- get_web_push_service: process-wide singleton accessor of WebPushService (the REST endpoints live in app.api.web_push)
- MobilePushDeviceService / MobilePushTransport / MobilePushType / build_mobile_push_payload / current_host_id: native
  APNs/FCM device token registry and plaintext-free outer payload contract

[POS]
Standalone push module. Subscribes to ServerEventBus as an independent
consumer alongside NotificationDispatcher and BtwTaskNotifier. Handles
browser-closed offline notifications via W3C Push API + VAPID and the native
mobile device registry that does not expose sensitive plaintext outside the seal.
"""

from app.core.web_push.native_push import (
    MobilePushDelivery,
    MobilePushDeviceRecord,
    MobilePushDeviceService,
    MobilePushTransport,
    MobilePushType,
    build_mobile_push_payload,
    current_host_id,
    get_mobile_push_device_service,
)
from app.core.web_push.service import BroadcastResult, WebPushService, get_web_push_service

__all__ = [
    "BroadcastResult",
    "MobilePushDelivery",
    "MobilePushDeviceRecord",
    "MobilePushDeviceService",
    "MobilePushTransport",
    "MobilePushType",
    "WebPushService",
    "build_mobile_push_payload",
    "current_host_id",
    "get_mobile_push_device_service",
    "get_web_push_service",
]
