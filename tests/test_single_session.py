from contextlib import asynccontextmanager

import anyio
import pytest

from nonebot.permission import User
from utils import FakeMessage, make_fake_event


@pytest.mark.anyio
async def test_matcher_mutex():
    from nonebot.plugins.single_session import _running_matcher, matcher_mutex

    am = asynccontextmanager(matcher_mutex)
    event = make_fake_event()()
    event_1 = make_fake_event()()
    event_2 = make_fake_event(_session_id="test1")()
    event_3 = make_fake_event(_session_id=None)()

    async with am(event) as ctx:
        assert ctx is False
    assert not _running_matcher

    async with am(event) as ctx:
        async with am(event_1) as ctx_1:
            assert ctx is False
            assert ctx_1 is True
    assert not _running_matcher

    async with am(event) as ctx:
        async with am(event_2) as ctx_2:
            assert ctx is False
            assert ctx_2 is False
    assert not _running_matcher

    async with am(event_3) as ctx_3:
        assert ctx_3 is False
    assert not _running_matcher


@pytest.mark.anyio
async def test_concurrent_sessions_same_user_different_conversations():
    """测试同一用户在不同会话（私聊/群聊）中的并发隔离。

    场景重现：
    1. 同一用户（user_id 相同）在私聊和群聊中分别发送命令
    2. 两个会话各自触发响应器并暂停（pause），生成临时响应器
    3. 用户在私聊中补充参数
    4. 验证只有私聊会话的临时响应器被触发，群聊的不受影响

    核心约束：会话身份不能只按用户计算，必须区分会话上下文。
    """
    from nonebot.plugins.single_session import _running_matcher, matcher_mutex

    user_id = "user_64140"
    private_session_id = f"private_{user_id}"
    group_session_id = f"group_123_{user_id}"

    # 构造同用户、不同会话的事件
    private_event = make_fake_event(
        _user_id=user_id,
        _session_id=private_session_id,
        _message=FakeMessage("/cmd"),
    )()
    group_event = make_fake_event(
        _user_id=user_id,
        _session_id=group_session_id,
        _message=FakeMessage("/cmd"),
    )()

    # 验证：同一用户，不同会话 ID
    assert private_event.get_user_id() == group_event.get_user_id() == user_id
    assert private_event.get_session_id() != group_event.get_session_id()

    am = asynccontextmanager(matcher_mutex)

    # 阶段 1：两个会话并发启动 — 互不阻塞
    async with am(private_event) as ctx_private:
        assert ctx_private is False  # 私聊获取到锁

        async with am(group_event) as ctx_group:
            assert ctx_group is False  # 群聊也获取到锁（不同 session_id）

    assert not _running_matcher

    # 阶段 2：模拟 pause 后生成的临时响应器权限隔离
    # User.from_event 捕获事件的 session_id 作为权限匹配依据
    private_user = User.from_event(private_event)
    group_user = User.from_event(group_event)

    assert isinstance(private_user, User)
    assert isinstance(group_user, User)
    assert private_user.users == (private_session_id,)
    assert group_user.users == (group_session_id,)
    assert private_user.users != group_user.users

    # 阶段 3：模拟用户在私聊中补参数 — 验证只有私聊权限匹配
    private_reply = make_fake_event(
        _user_id=user_id,
        _session_id=private_session_id,
        _message=FakeMessage("补充的参数"),
    )()

    # 直接调用 User.__call__：私聊回复匹配私聊权限
    assert await private_user(bot=None, event=private_reply) is True
    # 私聊回复不匹配群聊权限
    assert await group_user(bot=None, event=private_reply) is False

    # 反向验证：群聊回复只匹配群聊权限
    group_reply = make_fake_event(
        _user_id=user_id,
        _session_id=group_session_id,
        _message=FakeMessage("补充的参数"),
    )()
    assert await group_user(bot=None, event=group_reply) is True
    assert await private_user(bot=None, event=group_reply) is False


@pytest.mark.anyio
async def test_same_session_id_blocks_concurrent():
    """验证当 get_session_id() 返回相同值时，并发会被正确阻塞。

    这解释了为什么适配器必须正确实现 get_session_id()
    —— 如果私聊和群聊返回相同的 session_id，
    单会话互斥锁会错误地将不同会话的事件视为同一会话。
    """
    from nonebot.plugins.single_session import _running_matcher, matcher_mutex

    event_a = make_fake_event(_user_id="user", _session_id="same_session")()
    event_b = make_fake_event(_user_id="user", _session_id="same_session")()

    assert event_a.get_session_id() == event_b.get_session_id()

    am = asynccontextmanager(matcher_mutex)

    async with am(event_a) as ctx_a:
        assert ctx_a is False  # 第一个获取锁
        async with am(event_b) as ctx_b:
            assert ctx_b is True  # 第二个被阻塞

    assert not _running_matcher


@pytest.mark.anyio
async def test_concurrent_sessions_mutex_timeout():
    """测试两个不同会话并发时，互斥锁的正确行为（含超时观察）。

    模拟场景：私聊命令先进入 pause，群聊命令紧接着到达。
    使用超时机制观察等待状态，验证两个会话不会互相阻塞。
    """
    from nonebot.plugins.single_session import _running_matcher, matcher_mutex

    user_id = "user_timeout"
    private_session = f"private_{user_id}"
    group_session = f"group_456_{user_id}"

    private_event = make_fake_event(
        _user_id=user_id, _session_id=private_session
    )()
    group_event = make_fake_event(
        _user_id=user_id, _session_id=group_session
    )()

    am = asynccontextmanager(matcher_mutex)

    # 私聊先获取锁
    async with am(private_event) as ctx_private:
        assert ctx_private is False

        # 群聊在超时内应该能获取锁（不同 session_id 不互斥）
        async with am(group_event) as ctx_group:
            assert ctx_group is False

    assert not _running_matcher

    # 反向验证：相同 session_id 在超时内无法获取锁
    same_event_1 = make_fake_event(_session_id="locked_session")()
    same_event_2 = make_fake_event(_session_id="locked_session")()

    async with am(same_event_1) as ctx1:
        assert ctx1 is False
        # 使用超时来观察：相同 session 的第二个事件被阻塞
        with anyio.move_on_after(0.1) as cancel_scope:
            async with am(same_event_2) as ctx2:
                assert ctx2 is True  # 被阻塞
            cancel_scope.cancel()

    assert not _running_matcher


@pytest.mark.anyio
async def test_user_permission_isolates_private_and_group():
    """验证 User 权限能正确隔离私聊和群聊会话。

    即使用户相同，只要 session_id 不同，User 权限就应该区分。
    这是 pause/reject 创建的临时响应器正确路由的基础。
    """
    user_id = "user_iso"
    private_sid = f"private_{user_id}"
    group_sid = f"group_789_{user_id}"

    # 模拟 pause 后 update_permission 创建的 User 权限
    private_event = make_fake_event(
        _user_id=user_id, _session_id=private_sid
    )()
    group_event = make_fake_event(
        _user_id=user_id, _session_id=group_sid
    )()

    private_user = User.from_event(private_event)
    group_user = User.from_event(group_event)

    # 验证权限不会交叉匹配
    for label, event_sid, user_checker, expect in [
        ("私聊回复 → 私聊权限", private_sid, private_user, True),
        ("私聊回复 → 群聊权限", private_sid, group_user, False),
        ("群聊回复 → 群聊权限", group_sid, group_user, True),
        ("群聊回复 → 私聊权限", group_sid, private_user, False),
    ]:
        reply = make_fake_event(
            _user_id=user_id, _session_id=event_sid
        )()
        result = await user_checker(bot=None, event=reply)
        assert result is expect, f"{label}: 期望 {expect}，实际 {result}"
