"""Bridge configuration: TOML file (default %APPDATA%\\KBE\\bridge.toml), overridable by KBE_BRIDGE_* variables."""

from __future__ import annotations

import os
import socket
import sys
from dataclasses import dataclass, field
from pathlib import Path

try:
    import tomllib
except ImportError:  # pragma: no cover - Python 3.10
    import tomli as tomllib  # type: ignore[no-redef]

TEMPLATE = """\
# KBE Bridge 配置
server_url = "ws://kbe-server:8080/ws/bridge"   # 平台地址（生产环境用 wss://）
token = ""                                       # 在平台“执行节点”页面创建的令牌
workdir = "D:/KBE_Work"                          # 生成的宏、测试日志、测试模型都放在这里（= CATIA_MCP_WORKDIR）
consent = "ask"                                  # ask：每次测试前弹窗确认；auto：自动同意；deny：拒绝所有测试
start_catia = false                              # false：只连接用户已启动的 CATIA
catia_mcp_safety = "macro"                       # read / write / macro（运行测试宏至少需要 macro）
# mcp_command = ["python", "-m", "catia_mcp"]    # 自定义 catia-mcp 启动命令
# fake_catia = true                              # 用模拟 CATIA（演示/测试，无需安装 CATIA）
# dotnet_compiler = "auto"                       # C#/VB.NET 编译器：auto（VS Roslyn → Windows 自带 .NET Framework）或 csc.exe 路径
# dotnet_interop_dir = "D:/KBE_Work/interop"      # CATIA 互操作程序集（kbe-bridge gen-interop 生成），有则启用强类型编译检查
"""


def default_config_path() -> Path:
    base = os.environ.get("APPDATA") or str(Path.home() / ".config")
    return Path(base) / "KBE" / "bridge.toml"


@dataclass
class BridgeConfig:
    server_url: str = "ws://127.0.0.1:8080/ws/bridge"
    token: str = ""
    workdir: Path = field(default_factory=lambda: Path.home() / "KBE_Work")
    consent: str = "ask"
    start_catia: bool = False
    catia_mcp_safety: str = "macro"
    mcp_command: list[str] | None = None
    fake_catia: bool = False
    dotnet_compiler: str = "auto"  # auto | fake | path to csc.exe / mcs
    dotnet_interop_dir: str | None = None  # CATIA interop assemblies (kbe-bridge gen-interop)
    hostname: str = field(default_factory=socket.gethostname)
    log_file: str | None = None
    packages_dir: Path = field(default_factory=lambda: default_config_path().parent / "mcp_packages")

    @classmethod
    def load(cls, path: Path | None = None) -> BridgeConfig:
        data: dict = {}
        p = path or default_config_path()
        if p.exists():
            data = tomllib.loads(p.read_text(encoding="utf-8-sig"))
        env = {k[len("KBE_BRIDGE_") :].lower(): v for k, v in os.environ.items() if k.startswith("KBE_BRIDGE_")}
        for k, v in env.items():
            if k in ("start_catia", "fake_catia"):
                data[k] = v.lower() in ("1", "true", "yes")
            elif k == "mcp_command":
                data[k] = v.split()
            else:
                data[k] = v
        known = {f for f in cls.__dataclass_fields__}
        cfg = cls(**{k: v for k, v in data.items() if k in known})
        cfg.workdir = Path(cfg.workdir).expanduser().resolve()
        if cfg.consent not in ("ask", "auto", "deny"):
            raise ValueError("consent must be ask / auto / deny")
        return cfg

    @property
    def uses_packages(self) -> bool:
        """catia-mcp comes from packages the platform pushes (not with the simulator or a custom command)."""
        return not (self.fake_catia or self.mcp_command)

    def mcp_cmd(self) -> list[str]:
        if self.mcp_command:
            return list(self.mcp_command)
        frozen = getattr(sys, "frozen", False)
        sub = "fake-mcp" if self.fake_catia else "mcp"
        return [sys.executable, sub] if frozen else [sys.executable, "-m", "kbe_bridge", sub]

    def mcp_env(self, package_dir: str | None = None) -> dict[str, str]:
        env = dict(os.environ)
        env.pop("KBE_MCP_PACKAGE", None)
        if package_dir:
            env["KBE_MCP_PACKAGE"] = package_dir
        env.update(
            {
                "CATIA_MCP_WORKDIR": str(self.workdir),
                "CATIA_MCP_SAFETY": self.catia_mcp_safety,
                "CATIA_MCP_START_CATIA": "1" if self.start_catia else "0",
                "PYTHONIOENCODING": "utf-8",
            }
        )
        return env
