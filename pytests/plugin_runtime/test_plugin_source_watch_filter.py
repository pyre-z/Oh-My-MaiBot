"""插件源码监听的路径判定。

针对真实事故：某插件重建自身 `.venv` 时，`watchfiles` 报出
`<plugin>/.venv/bin/activate_this.py`，旧实现只要后缀是 `.py` 且插件目录名
不在保留列表里就判定为「插件源码变化」，于是每写一个文件就触发一次全量热重载，
短时间内形成重载风暴。
"""

from pathlib import Path

import pytest

from src.plugin_runtime.integration import PluginRuntimeManager
from src.plugin_runtime.runner.manifest_validator import (
    is_non_source_plugin_subdirectory,
    is_reserved_plugin_directory,
)


def watchable(path: Path, root: Path) -> bool:
    return PluginRuntimeManager._is_watchable_plugin_source(path, [root])


@pytest.fixture()
def plugin_root(tmp_path: Path) -> Path:
    root = tmp_path / "plugins"
    root.mkdir()
    return root


@pytest.mark.parametrize(
    "relative",
    [
        "demo/plugin.py",
        "demo/integrations/qzone.py",
        "demo/core/store.py",
        "demo/_manifest.json",
    ],
)
def test_plugin_own_source_is_watchable(plugin_root: Path, relative: str) -> None:
    """插件自身的源码与清单必须继续触发重载，修复不能把正常热重载也关掉。"""
    assert watchable(plugin_root / relative, plugin_root) is True


@pytest.mark.parametrize(
    "relative",
    [
        "demo/.venv/bin/activate_this.py",
        "demo/.venv/lib/python3.13/site-packages/pydantic/main.py",
        "demo/node_modules/left-pad/index.js",
        "demo/__pycache__/plugin.cpython-313.pyc",
        "demo/data/cache.py",
    ],
)
def test_dependency_and_cache_paths_are_not_watchable(plugin_root: Path, relative: str) -> None:
    """依赖、缓存、数据目录里的 .py 不是插件源码，不得触发整插件重载。"""
    assert watchable(plugin_root / relative, plugin_root) is False


def test_venv_without_marker_still_excluded_by_dot_prefix(plugin_root: Path) -> None:
    """`.venv` 即使还没生成 pyvenv.cfg，也靠 `.` 前缀排除。"""
    assert watchable(plugin_root / "demo/.venv/bin/python3", plugin_root) is False


def test_plain_venv_directory_requires_pyvenv_marker(plugin_root: Path, tmp_path: Path) -> None:
    """不带点的 `venv` 仅在确有 pyvenv.cfg 时排除，避免误伤同名业务目录。"""
    assert is_non_source_plugin_subdirectory(plugin_root / "demo" / "venv") is False

    (plugin_root / "demo" / "venv").mkdir(parents=True)
    (plugin_root / "demo" / "venv" / "pyvenv.cfg").write_text("home = /usr/bin\n", encoding="utf-8")
    assert is_non_source_plugin_subdirectory(plugin_root / "demo" / "venv") is True
    assert watchable(plugin_root / "demo/venv/bin/activate_this.py", plugin_root) is False


@pytest.mark.parametrize("name", ["data", "__pycache__", "DATA", ".venv", ".git"])
def test_hidden_and_known_noise_names_are_excluded(name: str) -> None:
    """隐藏目录与已知噪音目录在两层判定上都应排除。"""
    path = Path("/tmp/plugins/demo") / name
    assert is_reserved_plugin_directory(path) is True
    assert is_non_source_plugin_subdirectory(path) is True


@pytest.mark.parametrize("name", ["node_modules", "Node_Modules", "site-packages", "dist-packages"])
def test_dependency_directories_are_non_source_but_not_reserved(name: str) -> None:
    """依赖目录只在插件内部层级排除；``plugins/`` 这一层的语义保持原样，不扩大改动面。"""
    path = Path("/tmp/plugins/demo") / name
    assert is_non_source_plugin_subdirectory(path) is True


def test_reserved_top_level_plugin_directory_is_not_watchable(plugin_root: Path) -> None:
    """plugins/ 这一层的保留目录（含隐藏目录）依然整体不参与监听。"""
    assert watchable(plugin_root / "data/whatever.py", plugin_root) is False
    assert watchable(plugin_root / ".cache/whatever.py", plugin_root) is False


def test_path_outside_plugin_root_is_not_watchable(plugin_root: Path, tmp_path: Path) -> None:
    """插件目录之外的 .py 与本次监听无关。"""
    outside = tmp_path / "elsewhere" / "module.py"
    outside.parent.mkdir()
    outside.write_text("", encoding="utf-8")
    assert watchable(outside, plugin_root) is False
