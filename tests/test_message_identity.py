"""测试消息段跨适配器身份保留。

验证场景:
1. 图卡消息: 带按钮和两张图片的卡片消息结构完整性
2. 转发: 跨适配器转发后消息段身份不丢失
3. 引用回复: 引用回复时消息 ID 与用户昵称保留
4. 纯文本对照: 验证 extract_plain_text 不污染富文本段数据
"""

from typing_extensions import override

import pytest

from nonebot.adapters import Bot, Event, Message, MessageSegment
from tests.utils import FakeMessage, FakeMessageSegment, make_fake_event


# ---------------------------------------------------------------------------
# helper: build a rich card message (图卡) with buttons and two images
# ---------------------------------------------------------------------------
def build_card_message() -> FakeMessage:
    """构建一条带按钮和两张图片的图卡消息。"""
    return FakeMessage([
        FakeMessageSegment.card("活动通知", FakeMessage([
            FakeMessageSegment.text("欢迎参加活动！"),
            FakeMessageSegment.image("https://example.com/pic1.jpg"),
            FakeMessageSegment.image("https://example.com/pic2.jpg"),
        ])),
        FakeMessageSegment.button("立即报名", "join", {"event_id": "42"}),
        FakeMessageSegment.button("查看详情", "detail", {"event_id": "42"}),
    ])


# ---------------------------------------------------------------------------
# 1. 图卡消息 — 结构完整性
# ---------------------------------------------------------------------------
def test_card_message_structure():
    """图卡消息内部的按钮和图片段应保持独立，不被混入文本。"""
    msg = build_card_message()

    # 段数量
    assert len(msg) == 3

    # 每段类型正确
    assert msg[0].type == "card"
    assert msg[1].type == "button"
    assert msg[2].type == "button"

    # 按钮参数独立存储，不被拼入 __str__
    btn = msg[1]
    assert btn.data["text"] == "立即报名"
    assert btn.data["action"] == "join"
    assert btn.data["params"] == {"event_id": "42"}
    # 按钮不是文本段
    assert not btn.is_text()
    # 按钮的 __str__ 不应泄露 params
    btn_str = str(btn)
    assert "event_id" not in btn_str

    # 卡片内容中的图片
    card_content = msg[0].data["content"]
    assert len(card_content) == 3
    assert card_content[0].type == "text"
    assert card_content[1].type == "image"
    assert card_content[2].type == "image"

    # 两张图片都在，且 URL 正确
    images = card_content["image"]
    assert len(images) == 2
    assert images[0].data["url"] == "https://example.com/pic1.jpg"
    assert images[1].data["url"] == "https://example.com/pic2.jpg"


# ---------------------------------------------------------------------------
# 2. 转发 — 跨适配器序列化/反序列化后段身份不丢失
# ---------------------------------------------------------------------------
def test_forward_preserves_segment_identity():
    """to_list → from_list 往返后，所有消息段的 type 和 data 不变。"""
    original = build_card_message()

    # 序列化（模拟跨适配器传输）
    serialized = original.to_list()

    assert len(serialized) == 3
    assert serialized[0]["type"] == "card"
    assert serialized[1]["type"] == "button"
    assert serialized[2]["type"] == "button"

    # 按钮 params 在序列化后完整
    assert serialized[1]["data"]["params"] == {"event_id": "42"}

    # 反序列化重建
    restored = FakeMessage.from_list(serialized)

    # 段类型一致
    assert restored[0].type == "card"
    assert restored[1].type == "button"
    assert restored[2].type == "button"

    # 按钮数据完整
    assert restored[1].data["text"] == "立即报名"
    assert restored[1].data["action"] == "join"
    assert restored[1].data["params"] == {"event_id": "42"}

    # 卡片内的图片完整
    card = restored["card", 0]
    inner = card.data["content"]
    assert len(inner["image"]) == 2

    # 再序列化应一致
    assert restored.to_list() == serialized


def test_forward_image_segments_all_preserved():
    """多条图片段全部保留，不只第一条。"""
    msg = FakeMessage([
        FakeMessageSegment.text("三张图："),
        FakeMessageSegment.image("https://example.com/a.png"),
        FakeMessageSegment.image("https://example.com/b.png"),
        FakeMessageSegment.image("https://example.com/c.png"),
    ])

    serialized = msg.to_list()
    assert len(serialized) == 4

    restored = FakeMessage.from_list(serialized)
    images = restored["image"]
    assert len(images) == 3
    assert images[0].data["url"] == "https://example.com/a.png"
    assert images[1].data["url"] == "https://example.com/b.png"
    assert images[2].data["url"] == "https://example.com/c.png"


# ---------------------------------------------------------------------------
# 3. 引用回复 — 消息 ID 与用户昵称保留
# ---------------------------------------------------------------------------
def test_quote_reply_preserves_message_id():
    """消息 ID 用于引用回复，序列化前后保持一致。"""
    msg = build_card_message()
    mid = msg.get_message_id()
    assert isinstance(mid, str)
    assert len(mid) == 16  # SHA256 hex[:16]

    # 往返后消息 ID 不变
    restored = FakeMessage.from_list(msg.to_list())
    assert restored.get_message_id() == mid


def test_user_display_name_preserved():
    """Event 携带用户昵称，不会回退为纯用户 ID。"""
    msg = FakeMessage([FakeMessageSegment.text("hello")])
    FakeEvent = make_fake_event(
        _user_id="uid_12345",
        _user_display_name="小明",
        _message=msg,
    )
    event = FakeEvent()

    assert event.get_user_id() == "uid_12345"
    assert event.get_user_display_name() == "小明"
    # 昵称不是用户 ID
    assert event.get_user_display_name() != event.get_user_id()


def test_user_display_name_falls_back_to_user_id():
    """未设置昵称时，get_user_display_name 回退到 get_user_id。"""
    msg = FakeMessage([FakeMessageSegment.text("hello")])
    FakeEvent = make_fake_event(
        _user_id="uid_12345",
        _user_display_name=None,
        _message=msg,
    )
    event = FakeEvent()

    assert event.get_user_display_name() == "uid_12345"


def test_event_get_message_id():
    """Event.get_message_id 委托给 Message.get_message_id。"""
    msg = build_card_message()
    FakeEvent = make_fake_event(
        _user_id="uid_1",
        _message=msg,
    )
    event = FakeEvent()

    assert event.get_message_id() == msg.get_message_id()


# ---------------------------------------------------------------------------
# 4. 纯文本对照 — extract_plain_text 不污染富文本段
# ---------------------------------------------------------------------------
def test_plain_text_excludes_rich_segments():
    """extract_plain_text 仅提取 is_text()=True 的段，按钮/图片不入文本。"""
    msg = build_card_message()
    plain = msg.extract_plain_text()

    # 按钮参数不应出现在纯文本中
    assert "event_id" not in plain
    assert "join" not in plain
    # 图片 URL 不应出现在纯文本中（image 不是 text 段）
    assert "pic1.jpg" not in plain
    assert "pic2.jpg" not in plain


def test_plain_text_includes_text_segments():
    """纯文本提取应包含文本段内容。"""
    msg = FakeMessage([
        FakeMessageSegment.text("你好"),
        FakeMessageSegment.image("https://example.com/img.png"),
        FakeMessageSegment.text("世界"),
    ])
    plain = msg.extract_plain_text()
    assert "你好" in plain
    assert "世界" in plain
    assert "img.png" not in plain


def test_event_get_plaintext_excludes_rich():
    """Event.get_plaintext 排除富文本段。"""
    msg = build_card_message()
    FakeEvent = make_fake_event(_message=msg)
    event = FakeEvent()

    plain = event.get_plaintext()
    assert "event_id" not in plain
    assert "pic1.jpg" not in plain
    assert "pic2.jpg" not in plain


# ---------------------------------------------------------------------------
# 5. 综合: 图卡 → 转发 → 回复 全链路
# ---------------------------------------------------------------------------
def test_full_chain_card_forward_reply():
    """完整链路: 构造图卡 → 序列化(转发) → 反序列化 → 引用回复。"""
    # 1. 构造图卡消息
    card_msg = build_card_message()
    original_id = card_msg.get_message_id()

    # 2. 模拟转发: 序列化
    wire = card_msg.to_list()

    # 3. 接收端重建
    received = FakeMessage.from_list(wire)
    assert received.get_message_id() == original_id

    # 4. 构建引用回复
    reply_msg = FakeMessage([
        FakeMessageSegment.reply(received.get_message_id()),
        FakeMessageSegment.text("已收到，谢谢！"),
    ])

    assert reply_msg[0].type == "reply"
    assert reply_msg[0].data["message_id"] == original_id
    assert reply_msg[1].type == "text"
    assert reply_msg[1].data["text"] == "已收到，谢谢！"


# ---------------------------------------------------------------------------
# 6. to_dict / from_list 边界情况
# ---------------------------------------------------------------------------
def test_empty_message_roundtrip():
    """空消息往返不异常。"""
    msg = FakeMessage()
    assert msg.to_list() == []
    restored = FakeMessage.from_list([])
    assert len(restored) == 0
    assert restored.get_message_id() != ""


def test_segment_to_dict_is_deep_copy():
    """to_dict 返回深拷贝，修改不影响原段。"""
    seg = FakeMessageSegment.button("test", "click", {"k": "v"})
    d = seg.to_dict()
    d["data"]["params"]["k"] = "modified"
    assert seg.data["params"]["k"] == "v"


def test_from_list_accepts_extra_keys():
    """from_list 忽略额外字段，不崩溃。"""
    restored = FakeMessage.from_list([
        {"type": "text", "data": {"text": "hello"}, "extra": "ignored"},
    ])
    assert len(restored) == 1
    assert restored[0].type == "text"
    assert restored[0].data["text"] == "hello"
