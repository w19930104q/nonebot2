"""事件去重插件

防止因 WebSocket 连接断开重连导致平台补发历史事件时重复处理。

工作原理:
- 事件到达时计算去重指纹
- 若指纹在已提交集合中且未过期，则忽略该事件
- 事件处理完毕后，将指纹标记为已提交
- 超出 TTL 的已提交记录自动清理

可通过 `EVENT_DEDUP_TTL` 环境变量或配置文件调整去重窗口时长，默认 5 分钟。
"""

from datetime import UTC, datetime, timedelta
import hashlib

from nonebot.adapters import Bot, Event
from nonebot.message import IgnoredException, event_postprocessor, event_preprocessor
from nonebot.plugin import PluginMetadata

__plugin_meta__ = PluginMetadata(
    name="事件去重",
    description="防止连接断开重连后事件重复处理",
    usage="加载插件后自动生效\n"
    "可通过 EVENT_DEDUP_TTL 配置去重窗口时长（默认 5 分钟）",
    type="application",
    homepage="https://github.com/nonebot/nonebot2/blob/master/nonebot/plugins/event_dedup.py",
    config=None,
    supported_adapters=None,
)


def _build_dedup_key(event: Event) -> str:
    """根据事件内容构建去重指纹。"""
    raw = "\0".join(
        (
            event.get_session_id(),
            event.get_type(),
            event.get_event_name(),
            event.get_user_id(),
            str(event.get_message()),
            event.get_event_description(),
        )
    )
    return hashlib.sha256(raw.encode()).hexdigest()


_committed: dict[str, datetime] = {}


@event_preprocessor
async def _check_duplicate(event: Event, bot: Bot) -> None:
    ttl: timedelta = bot.config.event_dedup_ttl
    key = _build_dedup_key(event)
    now = datetime.now(UTC)

    # 清理过期条目
    expired = [k for k, t in _committed.items() if now - t > ttl]
    for k in expired:
        del _committed[k]

    if key in _committed:
        raise IgnoredException("Duplicate event detected")


@event_postprocessor
async def _mark_committed(event: Event) -> None:
    key = _build_dedup_key(event)
    _committed[key] = datetime.now(UTC)
