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

# ---- Teamcenter 执行节点（stack = "teamcenter"）----
# stack = "catia"                                # catia：设计师电脑上的 CATIA；teamcenter：连接 Teamcenter 测试服务器的节点
# tc_mcp_jar = "D:/KBE/teamcenter-mcp/dist/teamcenter-mcp.jar"
# soa_libs = "D:/Siemens/Teamcenter/soa_client/java/libs"   # Teamcenter SOA 客户端 jar 所在目录
# java = "java"                                  # 运行 teamcenter-mcp 和生成程序的 java
# javac = "auto"                                 # JDK 的 javac（auto：JAVA_HOME 或 PATH）
# java_release = "11"                            # javac --release，按 SOA 库要求的 Java 版本设置
# fake_teamcenter = true                         # 用 Teamcenter 模拟器（fake-soa.jar 与 tc_mcp_jar 同目录）
# Teamcenter 账号不写在这里：在节点上设置环境变量 TC_MCP_USER、TC_MCP_PASSWORD_FILE（见 stacks/teamcenter/mcp/README.md）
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
    stack: str = "catia"  # catia | teamcenter
    tc_mcp_jar: str | None = None
    soa_libs: str | None = None
    java: str = "java"
    javac: str = "auto"
    java_release: str = "11"
    fake_teamcenter: bool = False
    hostname: str = field(default_factory=socket.gethostname)
    log_file: str | None = None
    # the bridge inside kbe-local: it and catia-mcp come with the platform's own code (no packages, no self-update)
    with_platform: bool = False
    packages_dir: Path = field(default_factory=lambda: default_config_path().parent / "mcp_packages")

    @classmethod
    def load(cls, path: Path | None = None) -> BridgeConfig:
        data: dict = {}
        p = path or default_config_path()
        if p.exists():
            data = tomllib.loads(p.read_text(encoding="utf-8-sig"))
        env = {k[len("KBE_BRIDGE_") :].lower(): v for k, v in os.environ.items() if k.startswith("KBE_BRIDGE_")}
        for k, v in env.items():
            if k in ("start_catia", "fake_catia", "fake_teamcenter"):
                data[k] = v.lower() in ("1", "true", "yes")
            elif k == "mcp_command":
                data[k] = v.split()
            else:
                data[k] = v
        known = {f for f in cls.__dataclass_fields__}
        cfg = cls(**{k: v for k, v in data.items() if k in known})
        workdir = Path(cfg.workdir).expanduser()
        if not workdir.is_absolute():  # relative to the config file (the installer writes workdir = "work")
            workdir = p.parent / workdir
        cfg.workdir = workdir.resolve()
        # catia-mcp packages live next to the config too (the install folder), not under the user profile
        packages = Path(cfg.packages_dir).expanduser() if "packages_dir" in data else Path("mcp_packages")
        if not packages.is_absolute():
            packages = p.parent / packages
        cfg.packages_dir = packages.resolve()
        if cfg.consent not in ("ask", "auto", "deny"):
            raise ValueError("consent must be ask / auto / deny")
        if cfg.stack not in ("catia", "teamcenter"):
            raise ValueError("stack must be catia / teamcenter")
        if cfg.stack == "teamcenter" and not (cfg.tc_mcp_jar or cfg.mcp_command):
            raise ValueError("stack = teamcenter needs tc_mcp_jar (path to teamcenter-mcp.jar)")
        return cfg

    @property
    def uses_packages(self) -> bool:
        """catia-mcp comes from packages the platform pushes (not with the simulator or a custom command)."""
        return self.stack == "catia" and not (self.fake_catia or self.mcp_command or self.with_platform)

    def soa_libs_dir(self) -> str | None:
        """SOA client jars; with the simulator the folder of teamcenter-mcp.jar (fake-soa.jar lies next to it)."""
        if self.fake_teamcenter and self.tc_mcp_jar:
            return str(Path(self.tc_mcp_jar).expanduser().resolve().parent)
        return self.soa_libs

    def mcp_cmd(self) -> list[str]:
        if self.mcp_command:
            return list(self.mcp_command)
        if self.stack == "teamcenter":
            jar = str(Path(self.tc_mcp_jar or "").expanduser().resolve())
            libs = self.soa_libs_dir()
            cp = os.pathsep.join([jar] + ([str(Path(libs) / "*")] if libs else []))
            return [self.java, "-Dfile.encoding=UTF-8", "-cp", cp, "kbe.tcmcp.Main"]
        frozen = getattr(sys, "frozen", False)
        sub = "fake-mcp" if self.fake_catia else "mcp"
        return [sys.executable, sub] if frozen else [sys.executable, "-m", "kbe_bridge", sub]

    def mcp_env(
        self, package_dir: str | None = None, extra_tools: str | None = None, package_version: str | None = None
    ) -> dict[str, str]:
        env = dict(os.environ)
        env.pop("KBE_MCP_PACKAGE", None)
        env.pop("KBE_MCP_PACKAGE_VERSION", None)
        env.pop("CATIA_MCP_EXTRA_TOOLS", None)
        if package_dir:
            env["KBE_MCP_PACKAGE"] = package_dir
        if package_version:  # catia-mcp prints it at start instead of its source version (designer 12-25)
            env["KBE_MCP_PACKAGE_VERSION"] = package_version
        if self.stack == "teamcenter":
            for k in ("JAVA_TOOL_OPTIONS", "_JAVA_OPTIONS"):  # their banner would land on stderr of every run
                env.pop(k, None)
            env["TC_MCP_WORKDIR"] = str(self.workdir)
            env["TC_MCP_JAVA"] = self.java
            env["TC_MCP_SOA_LIBS"] = self.soa_libs_dir() or ""
            if self.fake_teamcenter:
                env["TC_MCP_FAKE_STORE"] = str(self.workdir / "fake_tc_store.properties")
                env.setdefault("TC_MCP_USER", "kbe")  # the simulator's account
                env.setdefault("TC_MCP_PASSWORD", "kbe")
            return env
        bundled = Path(sys.executable).parent / "python" / "python.exe"  # packaged bridge with Python for .py tools
        if getattr(sys, "frozen", False) and bundled.is_file() and not env.get("CATIA_MCP_PYTHON"):
            env["CATIA_MCP_PYTHON"] = str(bundled)
        env.update(
            {
                "CATIA_MCP_WORKDIR": str(self.workdir),
                "CATIA_MCP_SAFETY": self.catia_mcp_safety,
                "CATIA_MCP_START_CATIA": "1" if self.start_catia else "0",
                "PYTHONIOENCODING": "utf-8",
            }
        )
        if extra_tools:  # a generated tool module under test (relay.py: mcp_dev)
            env["CATIA_MCP_EXTRA_TOOLS"] = extra_tools
        return env
