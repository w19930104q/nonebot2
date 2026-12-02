"""事件去重插件测试。

覆盖场景：
- 首次事件正常放行
- 相同事件第二次到达被忽略（去重）
- 不同事件不受影响
- 不同会话的相同内容事件不受影响
"""

from nonebug import App
import pytest

from nonebot.plugin.on import on_message

from utils import FakeMessage, make_fake_event


def _reset_dedup():
    """重置去重状态，避免跨测试污染。"""
    import nonebot.plugins.event_dedup as mod

    mod._committed.clear()


@pytest.mark.anyio
async def test_event_dedup_first_ok(app: App):
    """首次事件应正常通过不被忽略。"""
    import nonebot.plugins.event_dedup  # noqa: F401

    _reset_dedup()

    called = False
    matcher = on_message()

    @matcher.handle()
    async def _():
        nonlocal called
        called = True

    async with app.test_matcher(matcher) as ctx:
        bot = ctx.create_bot()
        event = make_fake_event(_message=FakeMessage("first_ok"))()
        ctx.receive_event(bot, event)

    assert called, "first event should not be blocked by dedup"


@pytest.mark.anyio
async def test_event_dedup_duplicate_ignored(app: App):
    """相同事件第二次应被忽略。"""
    import nonebot.plugins.event_dedup  # noqa: F401

    _reset_dedup()

    call_count = 0
    matcher = on_message()

    @matcher.handle()
    async def _():
        nonlocal call_count
        call_count += 1

    async with app.test_matcher(matcher) as ctx:
        bot = ctx.create_bot()
        event_cls = make_fake_event(_message=FakeMessage("dup_hello"))

        # 第一次：正常处理
        event1 = event_cls()
        ctx.receive_event(bot, event1)

        # 第二次：应被忽略
        event2 = event_cls()
        ctx.receive_event(bot, event2)

    assert call_count == 1, (
        f"duplicate event should be ignored, got {call_count} calls"
    )


@pytest.mark.anyio
async def test_event_dedup_different_events_pass(app: App):
    """不同内容的事件不应被去重。"""
    import nonebot.plugins.event_dedup  # noqa: F401

    _reset_dedup()

    call_count = 0
    matcher = on_message()

    @matcher.handle()
    async def _():
        nonlocal call_count
        call_count += 1

    async with app.test_matcher(matcher) as ctx:
        bot = ctx.create_bot()

        event_a = make_fake_event(_message=FakeMessage("diff_a"))()
        ctx.receive_event(bot, event_a)
        event_b = make_fake_event(_message=FakeMessage("diff_b"))()
        ctx.receive_event(bot, event_b)

    assert call_count == 2, (
        f"different events should both be processed, got {call_count} calls"
    )


@pytest.mark.anyio
async def test_event_dedup_different_session_same_content(app: App):
    """不同会话的相同内容事件不应互相去重。"""
    import nonebot.plugins.event_dedup  # noqa: F401

    _reset_dedup()

    call_count = 0
    matcher = on_message()

    @matcher.handle()
    async def _():
        nonlocal call_count
        call_count += 1

    async with app.test_matcher(matcher) as ctx:
        bot = ctx.create_bot()

        event_a = make_fake_event(
            _message=FakeMessage("session_test"), _session_id="session_a"
        )()
        ctx.receive_event(bot, event_a)
        event_b = make_fake_event(
            _message=FakeMessage("session_test"), _session_id="session_b"
        )()
        ctx.receive_event(bot, event_b)

    assert call_count == 2, (
        f"events from different sessions with same content should not be dedup'd, "
        f"got {call_count} calls"
    )
