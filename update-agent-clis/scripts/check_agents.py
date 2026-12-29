#!/usr/bin/env python3
"""扫描本机已安装的 agent CLI，输出：当前版本、最新版本、安装方式、建议升级命令。

只读取信息，不做任何修改——升级由调用方看完结果后再决定。

用法：
    check_agents.py            # 全部候选
    check_agents.py codex      # 只查指定的几个
"""

from __future__ import annotations

import json
import os
import platform
import re
import shutil
import subprocess
import sys
import unicodedata

# 镜像优先，且镜像必须直连。本机环境变量设了 http(s)_proxy，npm 默认会走它；
# 2026-09-28 实测经代理访问 npmmirror 只有约 20 KB/s（codex 的元数据要 78 秒，
# 必然撞上 npm view 的 40 秒超时），直连 6~13 MB/s。codex 平台包 tarball 162 MB。
# npm 的 --noproxy 按域名后缀匹配：npmmirror.com 同时覆盖 registry.npmmirror.com
# 和 tarball 实际所在的 cdn.npmmirror.com。注意 --no-proxy（带连字符）关不掉代理。
NPM_MIRROR = os.environ.get("NPM_MIRROR", "https://registry.npmmirror.com")
NPM_NOPROXY = os.environ.get("NPM_NOPROXY", "npmmirror.com")
PIP_MIRROR = os.environ.get("PIP_MIRROR", "https://pypi.tuna.tsinghua.edu.cn/simple")

AGY_MANIFEST = (
    "https://antigravity-cli-auto-updater-974169037036.us-central1.run.app/manifests/{}.json"
)

# 原生安装（不归 npm / brew 管）时，各工具自带的更新命令
SELF_UPDATE = {"claude": "claude update", "agy": "agy update"}

# 候选注册表：(二进制名, 来源, 包名)
# 来源为 npm / pypi 时包名必填；other 表示非包管理器安装（自更新或 curl 装的原生二进制）。
# 来源只说明"去哪查最新版"；实际安装方式一律由 detect_install 按真实路径判断。
# 这张表只是"起点"，不是白名单——PATH 上还有别的 agent CLI 时，
# 用下面的 derive_npm_pkg 单独查它即可。
KNOWN: list[tuple[str, str, str]] = [
    ("claude", "npm", "@anthropic-ai/claude-code"),
    ("codex", "npm", "@openai/codex"),
    ("gemini", "npm", "@google/gemini-cli"),
    ("qwen", "npm", "@qwen-code/qwen-code"),
    ("opencode", "npm", "opencode-ai"),
    ("crush", "npm", "@charmland/crush"),
    ("amp", "npm", "@sourcegraph/amp"),
    ("dsh", "npm", "@deepseek-ai/dsh"),
    ("aider", "pypi", "aider-chat"),
    ("agy", "agy", ""),
    ("goose", "other", ""),
    ("cursor-agent", "other", ""),
]

VERSION_RE = re.compile(r"\d+\.\d+\.\d+(?:[.-][0-9A-Za-z.]+)?")


def run(cmd: list[str], timeout: int) -> str:
    """跑一条命令取 stdout；失败或超时返回空串，绝不抛异常打断整张表。"""
    try:
        out = subprocess.run(
            cmd, capture_output=True, text=True, timeout=timeout, check=False
        )
        return out.stdout
    except (subprocess.TimeoutExpired, OSError):
        return ""


def current_version(binary: str) -> str:
    """跑 <binary> --version 并抠出版本号。

    多数 CLI 的输出里混着工具名（如 'codex-cli 0.155.1'），所以用正则抠而不是直接取整行。
    """
    out = run([binary, "--version"], timeout=20) or run([binary, "-V"], timeout=20)
    m = VERSION_RE.search(out)
    return m.group(0) if m else "?"


def latest_version(source: str, pkg: str) -> str:
    if source == "npm":
        out = run(
            ["npm", "view", pkg, "version", "--registry", NPM_MIRROR, f"--noproxy={NPM_NOPROXY}"],
            timeout=40,
        )
        m = VERSION_RE.search(out)
        return m.group(0) if m else ""
    if source == "pypi":
        # 不用镜像的 JSON API：清华的 /pypi/<包>/json 数据陈旧（2026-09-28 aider-chat 在那里
        # 还是 0.50.1，官方已是 0.86.2），simple 索引才是新的。pip index versions 读的正是
        # simple 索引、按 PEP 440 排序，结果就是 pip install -U 实际会装的版本。
        # 输出首行形如 "aider-chat (0.86.2)"。清华经代理不慢，不必绕开代理。
        # --disable-pip-version-check 省掉 pip 顺带查自身新版的请求：13 秒 -> 8 秒。
        out = run(
            ["pip", "index", "versions", pkg, "-i", PIP_MIRROR, "--disable-pip-version-check"],
            timeout=60,
        )
        m = VERSION_RE.search(out)
        return m.group(0) if m else ""
    if source in ("cask", "formula"):
        out = run(["brew", "info", f"--{source}", "--json=v2", pkg], timeout=60)
        try:
            data = json.loads(out)
            if source == "cask":
                # cask 版本可能形如 "2.43.1,4643048328658944"，逗号后是构建号
                return data["casks"][0]["version"].split(",")[0]
            return data["formulae"][0]["versions"]["stable"]
        except (ValueError, KeyError, IndexError):
            return ""
    if source == "agy":
        arch = {"x86_64": "amd64", "aarch64": "arm64"}.get(platform.machine(), platform.machine())
        url = AGY_MANIFEST.format(f"{platform.system().lower()}_{arch}")
        try:
            return json.loads(run(["curl", "-fsSL", "--max-time", "20", url], timeout=25))["version"]
        except (ValueError, KeyError):
            return ""
    return ""


def detect_install(real_path: str) -> tuple[str, str]:
    """按真实路径判断安装方式，返回 (cask|formula|npm|native, 包名)。

    brew 必须先于 npm 判断：用 formula 装的 Node 工具，路径里同样带 node_modules
    （.../Cellar/gemini-cli/<版本>/libexec/lib/node_modules/...）。
    """
    m = re.search(r"/(Caskroom|Cellar)/([^/]+)/", real_path)
    if m:
        return ("cask" if m.group(1) == "Caskroom" else "formula"), m.group(2)
    pkg = derive_npm_pkg(real_path)
    return ("npm", pkg) if pkg else ("native", "")


def is_current(cur: str, lat: str) -> bool:
    """当前版本不低于最新版即算已最新；镜像可能滞后，不能因此建议"降级"。"""
    if cur == lat:
        return True

    def nums(v: str) -> tuple[int, ...]:
        return tuple(int(x) for x in v.split("-")[0].split(".")[:3])

    try:
        return nums(cur) > nums(lat)
    except ValueError:
        return False


def derive_npm_pkg(real_path: str) -> str | None:
    """从二进制真实路径反推 npm 包名。

    比硬编码的映射表可信，因为路径反映的是实际安装位置。
    例：.../lib/node_modules/@openai/codex/bin/codex.js -> @openai/codex
    """
    marker = "/node_modules/"
    if marker not in real_path:
        return None
    rest = real_path.split(marker, 1)[1]
    parts = rest.split("/")
    if rest.startswith("@") and len(parts) >= 2:
        return f"{parts[0]}/{parts[1]}"
    return parts[0] if parts and parts[0] else None


def display_width(s: str) -> int:
    """终端显示宽度：东亚全角字符占 2 列。表格对齐全靠它。"""
    return sum(2 if unicodedata.east_asian_width(c) in "WF" else 1 for c in s)


def pad(s: str, width: int) -> str:
    return s + " " * max(0, width - display_width(s))


def render_table(rows: list[list[str]]) -> str:
    cols = len(rows[0])
    widths = [max(display_width(r[i]) for r in rows) for i in range(cols)]
    lines = []
    for idx, row in enumerate(rows):
        lines.append("  ".join(pad(c, widths[i]) for i, c in enumerate(row)).rstrip())
        if idx == 0:  # 表头下加分隔线
            lines.append("  ".join("-" * w for w in widths))
    return "\n".join(lines)


def main() -> int:
    wanted = set(sys.argv[1:])

    rows: list[list[str]] = [["名称", "当前", "最新", "状态", "安装方式", "升级命令"]]

    for name, source, pkg in KNOWN:
        if wanted and name not in wanted:
            continue

        binpath = shutil.which(name)
        if not binpath:
            continue  # 没装就跳过，不刷屏

        # 解析软链后的真实路径——本机 .local/bin/claude 就是指向 nvm 里 npm 安装的软链，
        # 不解析的话会把同一份安装误判成两份（claude update 就栽在这上面）。
        real = os.path.realpath(binpath)

        # 安装方式以路径为准（它是事实），注册表只用来决定去哪查最新版
        kind, derived = detect_install(real)
        if kind != "native":
            source, pkg = kind, derived

        cur = current_version(name)
        lat = latest_version(source, pkg)

        if kind == "npm":
            how = f"npm-global({pkg})"
            cmd = f"npm install -g {pkg}@latest --registry={NPM_MIRROR} --noproxy={NPM_NOPROXY}"
        elif kind in ("cask", "formula"):
            how = f"brew-{kind}({pkg})"
            cmd = f"brew upgrade --{kind} {pkg}"
        elif source == "pypi":
            how = f"pypi({pkg})"
            cmd = f"pip install -U {pkg} -i {PIP_MIRROR}"
        else:
            how = "原生安装"
            cmd = SELF_UPDATE.get(name, "用该工具自带的自更新命令，或查官方文档")

        if not lat:
            status, cmd = "未知", "（查不到最新版，见 SKILL.md 排查）"
        elif is_current(cur, lat):
            status, cmd = "已最新", "-"
        else:
            status = "可更新"

        rows.append([name, cur, lat or "?", status, how, cmd])

    if len(rows) == 1:
        print("没有探测到任何已安装的 agent CLI。")
        return 0

    print(render_table(rows))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
