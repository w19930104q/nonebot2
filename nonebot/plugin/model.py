"""本模块定义插件相关信息。

FrontMatter:
    mdx:
        format: md
    sidebar_position: 3
    description: nonebot.plugin.model 模块
"""

import contextlib
from dataclasses import dataclass, field
from types import ModuleType
from typing import TYPE_CHECKING, Any, Type  # noqa: UP035

from pydantic import BaseModel

from nonebot.matcher import Matcher
from nonebot.log import logger
from nonebot.utils import resolve_dot_notation

if TYPE_CHECKING:
    from nonebot.adapters import Adapter

    from .manager import PluginManager


@dataclass(eq=False)
class PluginMetadata:
    """插件元信息，由插件编写者提供"""

    name: str
    """插件名称"""
    description: str
    """插件功能介绍"""
    usage: str
    """插件使用方法"""
    type: str | None = None
    """插件类型，用于商店分类"""
    homepage: str | None = None
    """插件主页"""
    config: Type[BaseModel] | None = None  # noqa: UP006
    """插件配置项"""
    supported_adapters: set[str] | None = None
    """插件支持的适配器模块路径

    格式为 `<module>[:<Adapter>]`，`~` 为 `nonebot.adapters.` 的缩写。

    `None` 表示支持**所有适配器**。
    """
    extra: dict[Any, Any] = field(default_factory=dict)
    """插件额外信息，可由插件编写者自由扩展定义"""

    def get_supported_adapters(self) -> set[Type["Adapter"]] | None:  # noqa: UP006
        """获取当前已安装的插件支持适配器类列表"""
        if self.supported_adapters is None:
            return None

        adapters = set()
        for adapter in self.supported_adapters:
            with contextlib.suppress(ModuleNotFoundError, AttributeError):
                adapters.add(
                    resolve_dot_notation(adapter, "Adapter", "nonebot.adapters.")
                )
        return adapters


@dataclass(eq=False)
class Plugin:
    """存储插件信息"""

    name: str
    """插件名称，NoneBot 使用 文件/文件夹 名称作为插件名称"""
    module: ModuleType
    """插件模块对象"""
    module_name: str
    """点分割模块路径"""
    manager: "PluginManager"
    """导入该插件的插件管理器"""
    _generation: int = 0
    """插件代数，每次启用/停用递增，用于防止旧处理跨版本写入"""
    matcher: set[type[Matcher]] = field(default_factory=set)
    """插件加载时定义的 `Matcher`"""
    parent_plugin: "Plugin | None" = None
    """父插件"""
    sub_plugins: set["Plugin"] = field(default_factory=set)
    """子插件集合"""
    metadata: PluginMetadata | None = None
    """插件元信息"""

    @property
    def id_(self) -> str:
        """插件索引标识"""
        return (
            f"{self.parent_plugin.id_}:{self.name}" if self.parent_plugin else self.name
        )

    @property
    def enabled(self) -> bool:
        """插件是否处于启用状态"""
        return self._generation % 2 == 0

    @property
    def generation(self) -> int:
        """当前代数，用于 Matcher 比对"""
        return self._generation

    def disable(self) -> None:
        """停用插件：销毁所有已注册的 Matcher 并递增代数。

        已进入等待的旧处理会因为代数不匹配而无法继续发送消息。
        """
        if not self.enabled:
            return

        self._generation += 1

        for matcher_cls in list(self.matcher):
            with contextlib.suppress(Exception):
                matcher_cls.destroy()

        logger.opt(colors=True).info(
            f'Plugin "<y>{self.id_}</y>" disabled'
        )

    def enable(self) -> None:
        """重新启用插件：递增代数使旧 Matcher 实例全部失效。"""
        if self.enabled:
            return

        self._generation += 1

        logger.opt(colors=True).info(
            f'Plugin "<y>{self.id_}</y>" enabled'
        )

    def destroy_all_matchers(self) -> None:
        """强制销毁该插件所有已注册的 Matcher（含临时 Matcher）。"""
        for matcher_cls in list(self.matcher):
            with contextlib.suppress(Exception):
                matcher_cls.destroy()

