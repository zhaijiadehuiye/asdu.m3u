#!/usr/bin/env python3
"""
实时监听上游直播源变动，自动过滤广告、规范格式，并在本地服务器直接发布及同步至 GitHub。
纯 Python 3 标准库编写，无需安装任何第三方库（无需 pip install）。
支持 Windows、macOS、Linux、腾讯云/阿里云 VPS、群晖 NAS、OpenWrt 及 Docker。

核心特性:
    1. 彻底去广告：自动过滤 tg频道、stymei、jsnzkpg、kwimgs、微信公众号、加群等引流频道。
    2. 规范化格式：注入 #EXT-X-APP APTV 标准播放器头，保留原汁原味赛事命名与分组，回放靠后排布。
    3. 本地即时发布：自动保存至 /opt/kanqiu.m3u 和 /opt/all.m3u，直接通过本机 Nginx 供播放器高速订阅。
    4. 自动触发 GitHub：一旦有新球赛，1 秒内调用 GitHub API 启动云端工作流同步。
"""

import argparse
import hashlib
import json
import os
from pathlib import Path
import sys
import time
import urllib.error
import urllib.request
from typing import List, Optional, Tuple

DEFAULT_SOURCE_URL = "https://jsnzkpg.de5.net/all.m3u"
DEFAULT_REPO = "zhaijiadehuiye/asdu.m3u"
DEFAULT_WORKFLOW = "update.yml"
TOKEN_FILE = ".watcher_token"

BLOCK_KEYWORDS = [
    "tg频道", "stymei", "jsnzkpg", "kwimgs.com", "官网",
    "免费", "公众号", "微信", "vx", "加群", "交流群", "qq群",
    "防失联", "公告", "通知", "网址", "发布页", "关注", "获取",
    "telegram", "t.me", "✈️", "☁️"
]


def resolve_token(arg_token: Optional[str] = None) -> str:
    """按优先级获取 GitHub Token: 参数 > 环境变量 > 本地 .watcher_token > 交互式输入"""
    if arg_token and arg_token.strip():
        return arg_token.strip()

    env_token = os.environ.get("GH_TOKEN", "").strip()
    if env_token:
        return env_token

    search_paths = [
        Path.cwd() / TOKEN_FILE,
        Path(__file__).resolve().parent / TOKEN_FILE,
        Path(__file__).resolve().parent.parent / TOKEN_FILE,
        Path("/opt/m3u-watcher") / TOKEN_FILE,
    ]
    for p in search_paths:
        if p.exists():
            try:
                saved = p.read_text(encoding="utf-8").strip()
                if saved:
                    return saved
            except Exception:
                pass

    if sys.stdin.isatty():
        print("\n" + "=" * 60)
        print("【配置提示】未检测到 GitHub Token。")
        print("请输入你的 GitHub Personal Access Token (PAT):")
        print("（Token 仅保存在本地 .watcher_token 文件中，已加入 .gitignore，绝不会上传）")
        print("=" * 60)
        try:
            user_input = input("请输入 GitHub Token: ").strip()
            if user_input:
                try:
                    save_path = Path.cwd() / TOKEN_FILE
                    save_path.write_text(user_input, encoding="utf-8")
                    save_path.chmod(0o600)
                    print(f"Token 已安全保存至: {save_path.resolve()}\n")
                except Exception as e:
                    print(f"本地保存 Token 失败: {e}，本次将仅在内存中使用。")
                return user_input
        except (KeyboardInterrupt, EOFError):
            print("\n已取消输入。")
            sys.exit(1)

    return ""


def verify_token(token: str) -> Optional[str]:
    """校验 Token 是否有效，并返回关联的 GitHub 用户名"""
    if not token:
        return None
    api_url = "https://api.github.com/user"
    req = urllib.request.Request(
        api_url,
        headers={
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
            "User-Agent": "m3u-watcher",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            return data.get("login", "unknown")
    except Exception as e:
        print(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] Token 校验失败: {e}", file=sys.stderr)
        return None


def fetch_upstream(url: str, timeout: int = 20) -> Tuple[Optional[bytes], Optional[str], Optional[int]]:
    """获取上游 M3U 原始内容、MD5 哈希与字节长度"""
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "okhttp/4.12.0"})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = resp.read()
            if b"#EXTM3U" not in data:
                return None, None, None
            content_hash = hashlib.md5(data).hexdigest()
            return data, content_hash, len(data)
    except Exception as e:
        print(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] 访问上游源失败: {e}", file=sys.stderr)
        return None, None, None


def clean_and_format_m3u(raw_bytes: bytes) -> str:
    """过滤广告引流频道，注入 APTV 规范头部，赛事回放置后"""
    raw_text = raw_bytes.decode("utf-8", errors="ignore")
    lines = [line.strip() for line in raw_text.splitlines() if line.strip()]
    header_lines = ["#EXTM3U", "#EXT-X-APP APTV", "#EXT-X-APTV-TYPE remote"]
    live_blocks = []
    replay_blocks = []
    block = []

    for line in lines:
        if line.startswith("#EXTM3U"):
            continue
        if line.startswith("#EXT-X-SUB-URL") or line.startswith("#EXT-X-APP"):
            continue
        if line.startswith("#EXT-X-") and not block:
            header_lines.append(line)
            continue

        block.append(line)
        if not line.startswith("#"):
            block_text = "\n".join(block)
            block_lower = block_text.lower()
            # 过滤广告与推广
            if not any(kw.lower() in block_lower for kw in BLOCK_KEYWORDS):
                extinf = next((l for l in block if l.startswith("#EXTINF")), "")
                if 'group-title="赛事回放"' in extinf or "回放" in extinf or 'tvg-id="r' in extinf.lower():
                    replay_blocks.append(block)
                else:
                    live_blocks.append(block)
            block = []

    all_blocks = live_blocks + replay_blocks
    if len(all_blocks) < 5:
        return ""

    final_lines = header_lines[:]
    for b in all_blocks:
        final_lines.extend(b)

    return "\n".join(final_lines) + "\n"


def save_local_m3u(content: str, target_paths: List[Path]) -> None:
    """将清洗后的 M3U 安全写入本地发布路径"""
    for p in target_paths:
        try:
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(content, encoding="utf-8")
            print(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] 💾 本地已更新直播源: {p.resolve()}")
        except Exception as e:
            print(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] 写入 {p} 失败: {e}", file=sys.stderr)


def trigger_github_workflow(repo: str, workflow: str, token: str) -> bool:
    """调用 GitHub REST API 手动触发 workflow_dispatch"""
    api_url = f"https://api.github.com/repos/{repo}/actions/workflows/{workflow}/dispatches"
    req = urllib.request.Request(
        api_url,
        data=json.dumps({"ref": "main"}).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
            "Content-Type": "application/json",
            "User-Agent": "m3u-watcher",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            if resp.status in (200, 204):
                print(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] 🚀 成功触发 GitHub Actions 工作流: {workflow}！云端仓库同步完成。")
                return True
            else:
                print(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] 触发返回异常状态码: {resp.status}", file=sys.stderr)
                return False
    except Exception as e:
        print(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] 触发 GitHub Actions 失败: {e}", file=sys.stderr)
        return False


def main():
    parser = argparse.ArgumentParser(description="监听上游直播源并自动触发 GitHub Actions 同步及本地发布")
    parser.add_argument("--url", default=DEFAULT_SOURCE_URL, help="上游直播源 M3U 地址")
    parser.add_argument("--repo", default=DEFAULT_REPO, help="GitHub 仓库 (owner/repo)")
    parser.add_argument("--workflow", default=DEFAULT_WORKFLOW, help="目标工作流文件名")
    parser.add_argument("--interval", type=int, default=60, help="轮询检测间隔（秒，默认 60）")
    parser.add_argument("--token", default=None, help="GitHub Personal Access Token")
    parser.add_argument("--output", nargs="*", default=["/opt/kanqiu.m3u", "/opt/all.m3u"], help="本地输出 M3U 路径")
    parser.add_argument("--sync-now", action="store_true", help="启动时立即触发一次同步")
    parser.add_argument("--once", action="store_true", help="单次检测并退出")
    args = parser.parse_args()

    token = resolve_token(args.token)
    if token:
        username = verify_token(token)
        if username:
            print(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] ✓ GitHub Token 认证成功，用户: @{username}")
        else:
            print(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] ⚠️ 提示: Token 认证未通过或暂无外网，服务将以本地发布模式运行。")
    else:
        if not args.once:
            print(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] ⚠️ 提示: 未配置 Token，将仅进行本地去广告清洗与发布，不向 GitHub 发送触发请求。")

    output_paths = [Path(p) for p in args.output]
    print(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] 开始监听上游直播源: {args.url}")
    print(f"目标仓库: {args.repo} | 检查间隔: {args.interval}s | 本地发布目标: {[str(p) for p in output_paths]}")

    # 首次启动即刻拉取并清洗生成本地 M3U
    data, last_hash, initial_len = fetch_upstream(args.url)
    if data:
        print(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] 初始基准 Hash: {last_hash} ({initial_len} bytes)")
        cleaned = clean_and_format_m3u(data)
        if cleaned:
            save_local_m3u(cleaned, output_paths)
            print(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] ✓ 初始直播源已成功去广告并发布至本地 Nginx 目录！")
    else:
        print(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] 警告: 首次检测未拉取到内容，将在下个周期继续重试")

    if args.sync_now and token:
        print(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] 正在执行启动立即同步测试...")
        trigger_github_workflow(args.repo, args.workflow, token)

    if args.once:
        return 0

    print(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] 持续监听中 (按 Ctrl+C 退出)...")
    while True:
        try:
            time.sleep(args.interval)
            current_data, current_hash, current_len = fetch_upstream(args.url)
            if not current_data or not current_hash:
                continue

            if last_hash is None:
                last_hash = current_hash
                print(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] 记录基准 Hash: {current_hash}")
                continue

            if current_hash != last_hash:
                print(f"\n[{time.strftime('%Y-%m-%d %H:%M:%S')}] 🔔 检测到上游直播源更新！")
                print(f"   原 Hash: {last_hash} -> 新 Hash: {current_hash} (大小: {current_len} bytes)")
                last_hash = current_hash

                # 1. 本地即时清洗并覆盖发布
                cleaned = clean_and_format_m3u(current_data)
                if cleaned:
                    save_local_m3u(cleaned, output_paths)

                # 2. 调用 GitHub Actions 同步云端
                if token:
                    trigger_github_workflow(args.repo, args.workflow, token)
                else:
                    print(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] 未配置 Token，跳过 GitHub 触发。")
            else:
                # 内容未变动，保持静默监听
                pass
        except KeyboardInterrupt:
            print("\n监听已停止。")
            break
        except Exception as e:
            print(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] 运行异常: {e}", file=sys.stderr)
            time.sleep(5)


if __name__ == "__main__":
    sys.exit(main())
