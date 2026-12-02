from collections.abc import AsyncGenerator
import weakref

from nonebot.adapters import Event
from nonebot.internal.matcher.matcher import Matcher
from nonebot.message import IgnoredException, event_preprocessor
from nonebot.params import Depends
from nonebot.plugin import PluginMetadata

__plugin_meta__ = PluginMetadata(
    name="唯一会话",
    description="限制同一会话内同时只能运行一个响应器",
    usage="加载插件后自动生效",
    type="application",
    homepage="https://github.com/nonebot/nonebot2/blob/master/nonebot/plugins/single_session.py",
    config=None,
    supported_adapters=None,
)

_running_matcher: dict[str, weakref.ReferenceType] = {}


def _cleanup_running_matcher(matcher_cls: type[Matcher]) -> None:
    """响应器销毁时的会话清理钩子。

    清除 _running_matcher 中引用已死亡的弱引用条目，
    确保在插件重载后不会有残留的会话状态阻塞新事件。
    """
    dead_keys = [k for k, v in _running_matcher.items() if v() is None]
    for k in dead_keys:
        del _running_matcher[k]


Matcher.add_destroy_hook(_cleanup_running_matcher)


async def matcher_mutex(event: Event) -> AsyncGenerator[bool, None]:
    result = False
    try:
        session_id = event.get_session_id()
    except Exception:
        yield result
    else:
        # 先清理已死亡的弱引用
        dead_keys = [k for k, v in _running_matcher.items() if v() is None]
        for k in dead_keys:
            del _running_matcher[k]

        if ref := _running_matcher.get(session_id):
            running_event = ref()
            if running_event is None:
                del _running_matcher[session_id]
                _running_matcher[session_id] = weakref.ref(event)
                result = False
            else:
                result = running_event is not event
        else:
            _running_matcher[session_id] = weakref.ref(event)
            result = False
        yield result
        if not result:
            del _running_matcher[session_id]


@event_preprocessor
async def preprocess(mutex: bool = Depends(matcher_mutex)):
    if mutex:
        raise IgnoredException("Another matcher running")
