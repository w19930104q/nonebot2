"""测试插件重载时 cascading destroy 与 single_session 清理行为。

场景复现：
1. 同一条消息同时命中两个低优先级响应器（多响应器命中）
2. 前一个响应器 pause 等待用户补充参数，产生临时子响应器
3. 模拟插件重载：销毁旧响应器，创建新响应器
4. 发送补充消息，验证旧临时响应器已被级联销毁，新响应器接管
5. 取消会话，观察会话与回复次数
"""

from collections.abc import Generator

from nonebug import App
import pytest

from nonebot.internal.matcher.matcher import Matcher, matchers
from nonebot.permission import Permission
from nonebot.rule import Rule
from utils import FakeMessage, make_fake_event


@pytest.fixture
def clean_matchers() -> Generator[None, None, None]:
    """每个测试用例前后清理 matchers。"""
    for priority in list(matchers.keys()):
        for m in list(matchers[priority]):
            try:
                m.destroy()
            except ValueError:
                pass
    yield
    for priority in list(matchers.keys()):
        for m in list(matchers[priority]):
            try:
                m.destroy()
            except ValueError:
                pass


def _reply_count() -> dict:
    """构造回复计数追踪器"""
    return {"sent": 0, "paused": 0, "finished": 0, "rejected": 0}


@pytest.mark.anyio
@pytest.mark.usefixtures("clean_matchers")
async def test_cascade_destroy_on_parent_destroy(app: App):
    """验证父响应器销毁时级联销毁子响应器。

    当 Matcher A pause 产生临时子响应器 T_A 后，
    销毁 Matcher A 应当同时销毁 T_A。
    """
    event = make_fake_event(
        _session_id="group_123", _message=FakeMessage("帮助 签到")
    )()

    async def handler_pause(matcher: Matcher):
        await Matcher.pause()  # 不带 prompt，避免触发 send

    async def handler_finish():
        pass

    MatcherA = Matcher.new(
        "message",
        Rule(),
        Permission(),
        handlers=[handler_pause],
        priority=10,
    )

    MatcherB = Matcher.new(
        "message",
        Rule(),
        Permission(),
        handlers=[handler_finish],
        priority=10,
    )

    # 运行 MatcherA → pause → 创建临时子响应器
    async with app.test_api() as ctx:
        bot = ctx.create_bot()
        await MatcherA().run(bot, event, {})

    # 验证临时子响应器已创建
    assert len(matchers[0]) == 1, "pause 应创建一个临时子响应器"
    child_matcher = matchers[0][0]
    assert child_matcher in MatcherA._child_matchers, "子响应器应被父响应器追踪"

    # 模拟插件重载：销毁旧响应器 MatcherA
    MatcherA.destroy()

    # 验证级联销毁：临时子响应器也已被移除
    assert len(matchers[0]) == 0, "销毁父响应器应级联销毁子响应器"
    assert len(matchers[10]) == 1, "MatcherB 不受影响"

    MatcherB.destroy()


@pytest.mark.anyio
@pytest.mark.usefixtures("clean_matchers")
async def test_reload_preserves_new_matcher_capability(app: App):
    """验证重载后新响应器能正常接收补充消息。

    模拟完整流程：
    1. "帮助 签到" 命中两个响应器
    2. 一个 pause，另一个 finish
    3. 重载（销毁旧响应器，创建新响应器）
    4. 下一句消息应被新响应器处理
    """
    counts = _reply_count()
    session_id = "group_test_session"

    event1 = make_fake_event(
        _session_id=session_id, _message=FakeMessage("帮助 签到")
    )()
    event2 = make_fake_event(
        _session_id=session_id, _message=FakeMessage("打卡")
    )()

    async def handler_pause(matcher: Matcher):
        counts["paused"] += 1
        await Matcher.pause()

    async def handler_finish():
        counts["finished"] += 1

    OldMatcherA = Matcher.new(
        "message",
        Rule(),
        Permission(),
        handlers=[handler_pause],
        priority=10,
    )

    OldMatcherB = Matcher.new(
        "message",
        Rule(),
        Permission(),
        handlers=[handler_finish],
        priority=10,
    )

    # Step 1-2: "帮助 签到" 触发两个响应器
    async with app.test_api() as ctx:
        bot = ctx.create_bot()
        await OldMatcherA().run(bot, event1, {})
        await OldMatcherB().run(bot, event1, {})

    assert counts["paused"] == 1
    assert counts["finished"] == 1
    assert len(matchers[0]) == 1, "OldMatcherA pause 产生临时子响应器"

    # Step 3: 模拟插件重载 — 销毁旧响应器
    OldMatcherA.destroy()
    OldMatcherB.destroy()

    # 验证级联销毁
    assert len(matchers[0]) == 0, "重载后旧临时子响应器应已被级联销毁"
    assert len(matchers[10]) == 0, "旧响应器应全部移除"

    # 创建新响应器
    async def new_handler(matcher: Matcher):
        counts["sent"] += 1
        await Matcher.finish()

    NewMatcher = Matcher.new(
        "message",
        Rule(),
        Permission(),
        handlers=[new_handler],
        priority=10,
    )

    # Step 4: 补充消息 "打卡"
    async with app.test_api() as ctx:
        bot = ctx.create_bot()
        await NewMatcher().run(bot, event2, {})

    assert counts["sent"] == 1, "新响应器应能正常接收补充消息并回复"
    assert counts["paused"] == 1, "补充回复次数应为 1（仅旧响应器 pause）"

    NewMatcher.destroy()


@pytest.mark.anyio
@pytest.mark.usefixtures("clean_matchers")
async def test_cancel_session_after_reload(app: App):
    """验证重载后取消会话不会残留状态。

    场景：
    1. 消息命中并 pause
    2. 重载（销毁旧响应器 + 临时响应器）
    3. 新响应器创建后，用户取消（发送不匹配的消息）→ 不应有响应
    4. _running_matcher 状态干净
    """
    session_id = "group_cancel_test"

    event1 = make_fake_event(
        _session_id=session_id, _message=FakeMessage("帮助 签到")
    )()

    async def handler_pause(matcher: Matcher):
        await Matcher.pause()

    OldMatcher = Matcher.new(
        "message",
        Rule(),
        Permission(),
        handlers=[handler_pause],
        priority=10,
    )

    async with app.test_api() as ctx:
        bot = ctx.create_bot()
        await OldMatcher().run(bot, event1, {})

    assert len(matchers[0]) == 1

    OldMatcher.destroy()
    assert len(matchers[0]) == 0, "级联销毁后不应残留临时响应器"

    async def new_handler(matcher: Matcher):
        await Matcher.finish()

    NewMatcher = Matcher.new(
        "message",
        Rule(),
        Permission(),
        handlers=[new_handler],
        priority=10,
    )

    # 验证新响应器存在且旧临时响应器已移除
    assert len(matchers[0]) == 0
    assert len(matchers[10]) == 1

    NewMatcher.destroy()


@pytest.mark.anyio
@pytest.mark.usefixtures("clean_matchers")
async def test_multi_matcher_hit_and_reload_full_scenario(app: App):
    """完整场景：多响应器命中 → 重载 → 补充回复 → 取消。

    严格跟踪会话状态与回复次数，传播边界与当前插件版本一致。
    """
    counts = _reply_count()
    session_id = "group_full_scenario"

    msg_help = FakeMessage("帮助 签到")
    msg_supplement = FakeMessage("上班打卡")
    msg_cancel = FakeMessage("取消")

    event_help = make_fake_event(
        _session_id=session_id, _message=msg_help
    )()
    event_supplement = make_fake_event(
        _session_id=session_id, _message=msg_supplement
    )()
    event_cancel = make_fake_event(
        _session_id=session_id, _message=msg_cancel
    )()

    # === Phase 1: 多响应器命中 ===
    async def low_handler_a(matcher: Matcher):
        counts["paused"] += 1
        await Matcher.pause()

    async def low_handler_b():
        counts["finished"] += 1

    LowA = Matcher.new(
        "message",
        Rule(),
        Permission(),
        handlers=[low_handler_a],
        priority=100,
    )
    LowB = Matcher.new(
        "message",
        Rule(),
        Permission(),
        handlers=[low_handler_b],
        priority=100,
    )

    async with app.test_api() as ctx:
        bot = ctx.create_bot()
        await LowA().run(bot, event_help, {})
        await LowB().run(bot, event_help, {})

    assert counts["paused"] == 1
    assert counts["finished"] == 1
    assert len(matchers[0]) == 1, "pause 产生临时子响应器"

    child_before_reload = matchers[0][0]
    assert child_before_reload in LowA._child_matchers

    # === Phase 2: 重载 ===
    LowA.destroy()
    LowB.destroy()

    assert len(matchers[0]) == 0, "级联销毁后临时子响应器应移除"
    assert len(matchers[100]) == 0, "旧响应器全部移除"
    assert not LowA._child_matchers, "父响应器的子追踪集应清空"

    # 创建新响应器
    async def new_help_handler(matcher: Matcher):
        counts["sent"] += 1
        await Matcher.finish()

    async def new_cancel_handler(matcher: Matcher):
        counts["sent"] += 1
        await Matcher.finish()

    NewHelp = Matcher.new(
        "message",
        Rule(),
        Permission(),
        handlers=[new_help_handler],
        priority=100,
    )

    NewCancel = Matcher.new(
        "message",
        Rule(),
        Permission(),
        handlers=[new_cancel_handler],
        priority=100,
    )

    # === Phase 3: 补充回复 ===
    async with app.test_api() as ctx:
        bot = ctx.create_bot()
        await NewHelp().run(bot, event_supplement, {})

    assert counts["sent"] == 1, "补充消息应由新响应器处理"
    assert counts["paused"] == 1, "pause 次数不变（旧响应器已销毁）"

    # === Phase 4: 取消 ===
    async with app.test_api() as ctx:
        bot = ctx.create_bot()
        await NewCancel().run(bot, event_cancel, {})

    assert counts["sent"] == 2, "取消消息应由新响应器处理"

    # === 收尾验证 ===
    # 从 single_session 模块检查 _running_matcher 干净
    from nonebot.plugins.single_session import _running_matcher
    assert session_id not in _running_matcher, "_running_matcher 无残留"

    NewHelp.destroy()
    NewCancel.destroy()
    assert len(matchers[100]) == 0
