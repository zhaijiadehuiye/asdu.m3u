#!/usr/bin/env python3
"""
实时并发聚合全网 17 个体育直播源平台（咖啡、大米、88看球、豆包、JRKAN等），
全自动去广告、去重、智能分类与排序，本地 Nginx 毫秒级发布并同步至 GitHub。
纯 Python 3 标准库编写，无需安装任何第三方库（无需 pip install）。
"""

import argparse
import concurrent.futures
import hashlib
import json
import os
from pathlib import Path
import re
import sys
import time
import urllib.error
import urllib.request
from typing import Dict, List, Optional, Set, Tuple

DEFAULT_REPO = "zhaijiadehuiye/asdu.m3u"
DEFAULT_WORKFLOW = "update.yml"
TOKEN_FILE = ".watcher_token"

# 作者 17 大体育直播源全平台列表
SOURCES: List[Tuple[str, str]] = [
    ("咖啡体育", "https://jsnzkpg.de5.net/all.m3u"),
    ("大米体育", "https://stymei.pages.dev/live.m3u"),
    ("88看球", "https://stymei1.pages.dev/live.m3u"),
    ("178体育", "https://stymei2.pages.dev/live.m3u"),
    ("310体育", "https://stymei3.pages.dev/live.m3u"),
    ("豆包体育", "https://stymei4.pages.dev/live.m3u"),
    ("鲸鱼体育", "https://stymei5.pages.dev/live.m3u"),
    ("看球通", "https://stymei6.pages.dev/live.m3u"),
    ("球吧体育", "https://stymei7.pages.dev/live.m3u"),
    ("松果体育", "https://stymei8.pages.dev/live.m3u"),
    ("天天体育", "https://stymei9.pages.dev/live.m3u"),
    ("一代体育", "https://stymei10.pages.dev/live.m3u"),
    ("JRKAN体育", "https://stymei11.pages.dev/live.m3u"),
    ("OK体育", "https://stymei12.pages.dev/live.m3u"),
    ("说球帝", "https://stymei13.pages.dev/live.m3u"),
    ("海星体育", "https://stymei14.pages.dev/live.m3u"),
    ("U球体育", "https://stymei15.pages.dev/live.m3u"),
]

# 广告/引流关键词过滤词表（命中即整条删除）
BLOCK_KEYWORDS = [
    "tg频道", "stymei", "jsnzkpg", "kwimgs.com", "官网",
    "公众号", "微信", "vx", "加群", "微信群", "交流群", "qq群", "球迷群", "粉丝群", "入群", "进群", "电报群", "tg群", "群聊",
    "防失联", "公告", "通知", "网址", "发布页", "获取", "永久免费", "永久地址",
    "telegram", "t.me", "✈️", "☁️",
    "客服", "代理", "加盟", "商务", "打赏", "赞助",
    "收费", "买球", "下注", "盘口", "赌球", "赌博", "波胆", "开户", "注册送", "充值",
    "偷盗", "盗用", "严禁", "违者必究", "请勿相信"
]

# 重点联赛置顶优先级（数字越小越靠前）
TOP_LEAGUES_ORDER = [
    "五大联赛", "英超", "西甲", "德甲", "意甲", "法甲",
    "欧冠", "欧联", "亚冠", "中超", "国足", "世预赛", "世界杯",
    "NBA", "CBA", "F1", "综合体育"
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


def fetch_one_source(src: Tuple[str, str], timeout: int = 12) -> Tuple[str, str]:
    """并发抓取单源内容"""
    name, url = src
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "okhttp/4.12.0"})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = resp.read().decode("utf-8", errors="ignore")
            if "#EXTM3U" in data:
                return name, data
    except Exception:
        pass
    return name, ""


def fetch_all_sources(sources: List[Tuple[str, str]]) -> Tuple[List[Tuple[str, str]], str]:
    """并发抓取所有 17 个源并计算联合 Hash"""
    results: List[Tuple[str, str]] = []
    hasher = hashlib.md5()

    with concurrent.futures.ThreadPoolExecutor(max_workers=min(len(sources), 16)) as executor:
        for name, text in executor.map(fetch_one_source, sources):
            if text:
                results.append((name, text))
                hasher.update(name.encode("utf-8"))
                hasher.update(hashlib.md5(text.encode("utf-8")).digest())

    combined_hash = hasher.hexdigest()
    return results, combined_hash


def is_official_stream(extinf: str) -> bool:
    """过滤买球主播，严格只保留官方解说、原声、纯直播与无广告标签"""
    title = extinf.split(",", 1)[-1].strip() if "," in extinf else extinf

    # 1. 赛事回放全部保留（均为官方录播/集锦）
    if 'group-title="赛事回放"' in extinf or "回放" in extinf or 'tvg-id="r' in extinf.lower() or "回放" in title:
        return True

    title_lower = title.lower()

    # 2. 如果包含短横线分割（如 "西甲 埃尔切 vs 马竞 - 中文解说29"）
    if " - " in title:
        suffix = title.rsplit(" - ", 1)[-1].strip()
        # 官方后缀必须严格匹配官方解说/信号特征，不能是主播人名（如 "老徐说球"、"安安"、"二狗聊球"）
        if re.search(r"^(中文解说|原声|现场原声|英文原声|直播|高清|标清|超清)\d*$", suffix):
            return True
        return False

    # 3. 如果不包含短横线分割，必须带有无广告官方直播特征标签（如 [M3U8]、[FLV]、[中]、(高清B)、(线路Q1) 等）
    official_tags = ["[m3u8]", "[flv]", "[中]", "高清", "标清", "超清", "线路", "中文解说", "原声", "直播"]
    if any(tag in title_lower for tag in official_tags):
        return True

    return False


def clean_and_aggregate_sources(fetched_data: List[Tuple[str, str]]) -> Tuple[str, int, int]:
    """对所有抓取结果进行广告过滤、URL去重、赛事分类与重组"""
    header_lines = ["#EXTM3U", "#EXT-X-APP APTV", "#EXT-X-APTV-TYPE remote"]
    seen_urls: Set[str] = set()
    live_blocks: List[Tuple[int, List[str]]] = []
    replay_blocks: List[List[str]] = []

    for source_name, text in fetched_data:
        lines = [line.strip() for line in text.splitlines() if line.strip()]
        block: List[str] = []

        for line in lines:
            if line.startswith("#EXTM3U") or line.startswith("#EXT-X-"):
                continue

            block.append(line)
            if not line.startswith("#"):
                stream_url = line.strip()
                block_text = "\n".join(block)
                block_lower = block_text.lower()

                # 1. 过滤任何广告或引流
                is_ad = any(kw.lower() in block_lower for kw in BLOCK_KEYWORDS)
                extinf = next((l for l in block if l.startswith("#EXTINF")), "")
                is_official = is_official_stream(extinf)

                # 2. 检查合法 URL、官方源，并全局去重
                if not is_ad and is_official and stream_url.startswith("http") and stream_url not in seen_urls:
                    seen_urls.add(stream_url)
                    
                    # 判断回放还是实时直播
                    if 'group-title="赛事回放"' in extinf or "回放" in extinf or 'tvg-id="r' in extinf.lower():
                        replay_blocks.append(block)
                    else:
                        # 计算排序优先级（核心联赛优先展示）
                        priority = 99
                        for idx, league in enumerate(TOP_LEAGUES_ORDER):
                            if league.lower() in extinf.lower():
                                priority = idx
                                break
                        live_blocks.append((priority, block))
                block = []

    if len(seen_urls) < 5:
        return "", 0, 0

    # 实时直播按核心联赛优先级排序
    live_blocks.sort(key=lambda x: x[0])

    final_lines = header_lines[:]
    for _, b in live_blocks:
        final_lines.extend(b)
    for b in replay_blocks:
        final_lines.extend(b)

    final_content = "\n".join(final_lines) + "\n"
    return final_content, len(live_blocks), len(replay_blocks)


def save_local_m3u(content: str, target_paths: List[Path]) -> None:
    """写入本地 Nginx 静态目录"""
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
    parser = argparse.ArgumentParser(description="监听并聚合全网 17 个体育源，过滤广告并在本地及云端发布")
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
            print(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] ⚠️ 提示: 未配置 Token，将仅进行本地去广告清洗与发布。")

    output_paths = [Path(p) for p in args.output]
    print(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] 开始聚合监听 {len(SOURCES)} 个全平台体育直播源...")
    print(f"目标仓库: {args.repo} | 检查间隔: {args.interval}s | 本地发布目标: {[str(p) for p in output_paths]}")

    # 首次启动即刻拉取并清洗生成本地 M3U
    fetched, last_hash = fetch_all_sources(SOURCES)
    if fetched:
        cleaned, live_cnt, replay_cnt = clean_and_aggregate_sources(fetched)
        if cleaned:
            save_local_m3u(cleaned, output_paths)
            print(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] ✓ 17平台全量聚合成功！共精选 {live_cnt + replay_cnt} 个无广告频道（实时直播 {live_cnt} 个，回放 {replay_cnt} 个）")
    else:
        print(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] 警告: 首次检测未拉取到内容，将在下个周期重试")

    if args.sync_now and token:
        print(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] 正在执行启动立即同步测试...")
        trigger_github_workflow(args.repo, args.workflow, token)

    if args.once:
        return 0

    print(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] 持续高频监听中 (按 Ctrl+C 退出)...")
    while True:
        try:
            time.sleep(args.interval)
            fetched, current_hash = fetch_all_sources(SOURCES)
            if not fetched:
                continue

            if last_hash is None:
                last_hash = current_hash
                print(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] 记录联合基准 Hash: {current_hash}")
                continue

            if current_hash != last_hash:
                print(f"\n[{time.strftime('%Y-%m-%d %H:%M:%S')}] 🔔 检测到 17 大体育源出现更新！")
                print(f"   原 Hash: {last_hash} -> 新 Hash: {current_hash}")
                last_hash = current_hash

                # 1. 本地即时清洗并覆盖发布
                cleaned, live_cnt, replay_cnt = clean_and_aggregate_sources(fetched)
                if cleaned:
                    save_local_m3u(cleaned, output_paths)
                    print(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] ✓ 本地 M3U 已极速更新，共 {live_cnt + replay_cnt} 个频道（实时直播 {live_cnt} 个）")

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
