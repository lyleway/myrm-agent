"""
[INPUT] models.base::Base (POS: ORM 模型基类)
[OUTPUT] MobilePushDevice: 移动端 APNs / FCM 设备令牌登记
[POS] 移动原生推送设备令牌表。每行按宿主、设备、通道隔离；凭据类别记录登记它的访问凭据，撤销该类凭据时级联清理。
"""

from datetime import datetime

from sqlalchemy import DateTime, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column

from .base import Base


class MobilePushDevice(Base):
    """移动端原生推送设备令牌。

    同一宿主上的同一设备每个通道（apns / fcm）一条记录，重新登记只更新令牌与凭据类别；
    不同宿主或不同设备互不覆盖。令牌原文只供发送使用，不写日志、不在接口应答中回显。
    """

    __tablename__ = "mobile_push_devices"

    host_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    device_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    transport: Mapped[str] = mapped_column(String(16), primary_key=True)
    token: Mapped[str] = mapped_column(Text, nullable=False)
    # The credential class that admitted the registration (pair, browser or open_network); NULL when no revocation reaches it.
    credential_class: Mapped[str | None] = mapped_column(String(16), nullable=True)

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
