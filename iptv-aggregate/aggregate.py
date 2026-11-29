#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
IPTV 5大核心源深度抓取、规范化去重、分类聚合与权重排序
支持生成 3 种规格的订阅文件:
  1. live.m3u       - 全量标准聚合版 (多源按权重自动排序融合)
  2. live_lite.m3u  - 精选极速版 (央视/卫视/港澳台/体育/影视，每台优选4条高品质线路)
  3. live_named.m3u - 来源标注版 (台名后缀标注来源平台，方便排查连通性)
"""

import argparse
import concurrent.futures
import os
import re
import ssl
import sys
import time
import urllib.request
from collections import defaultdict
from pathlib import Path
from typing import Dict, List, Optional, Set, Tuple

# 5 大核心上游直播源与权威权重分配
SOURCES = [
    {
        "name": "Kimentanm",
        "urls": [
            "https://cdn.jsdelivr.net/gh/Kimentanm/aptv@master/m3u/iptv.m3u",
            "https://gcore.jsdelivr.net/gh/Kimentanm/aptv@master/m3u/iptv.m3u",
            "https://ghproxy.net/https://raw.githubusercontent.com/Kimentanm/aptv/master/m3u/iptv.m3u",
            "https://raw.githubusercontent.com/Kimentanm/aptv/master/m3u/iptv.m3u",
        ],
        "weight": 100,
        "desc": "APTV 精选 4K/8K/央视/卫视主线",
    },
    {
        "name": "YanG",
        "urls": [
            "https://cdn.jsdelivr.net/gh/YanG-1989/m3u@main/Gather.m3u",
            "https://gcore.jsdelivr.net/gh/YanG-1989/m3u@main/Gather.m3u",
            "https://iptv.yang-1989.xyz/playlist.m3u",
        ],
        "weight": 90,
        "desc": "咪视/中国/港台优质中继",
    },
    {
        "name": "itvlist",
        "urls": [
            "https://cdn.jsdelivr.net/gh/mzky/checklist@master/itvlist.m3u",
            "https://gcore.jsdelivr.net/gh/mzky/checklist@master/itvlist.m3u",
            "https://ghproxy.net/https://raw.githubusercontent.com/mzky/checklist/master/itvlist.m3u",
            "https://raw.githubusercontent.com/mzky/checklist/master/itvlist.m3u",
        ],
        "weight": 85,
        "desc": "央卫视/科教/少儿高频维护源",
    },
    {
        "name": "suxuang",
        "urls": [
            "https://cdn.jsdelivr.net/gh/suxuang/myIPTV@main/ipv6.m3u",
            "https://gcore.jsdelivr.net/gh/suxuang/myIPTV@main/ipv6.m3u",
            "https://ghproxy.net/https://raw.githubusercontent.com/suxuang/myIPTV/main/ipv6.m3u",
            "https://raw.githubusercontent.com/suxuang/myIPTV/main/ipv6.m3u",
        ],
        "weight": 80,
        "desc": "咪咕/全国各省卫视/港澳台",
    },
    {
        "name": "裤佬",
        "urls": [
            "http://iptv.445569.xyz/live.m3u",
            "https://iptv.445569.xyz/live.m3u",
        ],
        "weight": 70,
        "desc": "全网超全地市级地方台/特色轮播",
    },
]

# EPG 节目预告多源联合配置
EPG_URLS = [
    "https://live.fanmingming.com/e.xml",
    "https://iptv.yang-1989.xyz/epg.xml",
    "http://epg.51zmt.top:8000/api/diyp/",
]

HEADER_TEMPLATE = (
    f'#EXTM3U x-tvg-url="{",".join(EPG_URLS)}"\n'
    "#EXT-X-APP APTV\n"
    "#EXT-X-APTV-TYPE remote\n"
)

# 广告/失效/非法关键词过滤
BLOCK_KEYWORDS = [
    "tg频道", "stymei", "jsnzkpg", "kwimgs.com", "官网",
    "公众号", "微信", "vx", "加群", "微信群", "交流群", "qq群", "球迷群", "粉丝群",
    "入群", "进群", "电报群", "tg群", "群聊", "防失联", "公告", "通知",
    "网址", "发布页", "获取", "永久免费", "永久地址", "telegram", "t.me",
    "客服", "代理", "加盟", "商务", "打赏", "赞助", "收费", "买球", "下注",
    "盘口", "赌球", "赌博", "波胆", "开户", "注册送", "充值", "偷盗", "盗用",
    "严禁", "违者必究", "请勿相信", "菠菜", "六合彩", "荷官", "澳门新葡京"
]

# CCTV 官方标准名称映射
CCTV_NAMES = {
    "1": "综合", "2": "财经", "3": "综艺", "4": "中文国际", "5": "体育",
    "5+": "体育赛事", "6": "电影", "7": "国防军事", "8": "电视剧", "9": "纪录",
    "10": "科教", "11": "戏曲", "12": "社会与法", "13": "新闻", "14": "少儿",
    "15": "音乐", "16": "奥林匹克", "17": "农业农村", "4K": "超高清", "8K": "超高清"
}

# 卫视列表
SATELLITE_PROVINCES = [
    "北京", "天津", "河北", "山西", "内蒙古", "辽宁", "吉林", "黑龙江",
    "东方", "上海东方", "江苏", "浙江", "安徽", "东南", "福建东南", "江西", "山东",
    "河南", "湖北", "湖南", "广东", "深圳", "广西", "海南", "重庆",
    "四川", "贵州", "云南", "西藏", "陕西", "甘肃", "青海", "宁夏", "新疆", "兵团"
]

# 重点分组展示顺序
GROUP_ORDER = [
    "央视频道",
    "卫视频道",
    "港澳台",
    "体育频道",
    "影视轮播",
    "少儿动漫",
    "地方频道",
    "网络特色",
    "其他频道",
]


class ChannelStream:
    def __init__(self, raw_extinf: str, url: str, source_name: str, weight: int):
        self.raw_extinf = raw_extinf
        self.url = url.strip()
        self.source_name = source_name
        self.weight = weight

        # 解析 EXTINF 属性
        self.tvg_id = self._extract_attr(r'tvg-id="([^"]*)"')
        self.tvg_name = self._extract_attr(r'tvg-name="([^"]*)"')
        self.tvg_logo = self._extract_attr(r'tvg-logo="([^"]*)"')
        self.group_title = self._extract_attr(r'group-title="([^"]*)"')

        # 提取展示标题
        if "," in raw_extinf:
            self.display_title = raw_extinf.split(",", 1)[-1].strip()
        else:
            self.display_title = self.tvg_name or self.tvg_id or "未知频道"

        # 规范化频道名称与所属分类
        self.norm_name = self._normalize_name(self.display_title)
        self.category = self._classify_group(self.norm_name, self.group_title)

    def _extract_attr(self, pattern: str) -> str:
        m = re.search(pattern, self.raw_extinf, re.IGNORECASE)
        return m.group(1).strip() if m else ""

    @staticmethod
    def _normalize_name(title: str) -> str:
        """规范化频道名"""
        name = title.strip()
        # 清除画质、编码与网络标签
        name = re.sub(r"\[(1080p|720p|4k|8k|hevc|h265|ipv6|移动|电信|联通|中继|专线)[^\]]*\]", "", name, flags=re.I)
        name = re.sub(r"\((1080p|720p|4k|8k|hevc|h265|ipv6|移动|电信|联通|中继|专线)[^\)]*\)", "", name, flags=re.I)

        # 1. 规范化 CCTV
        m_cctv = re.match(r"^CCTV[-_\s]*(4K|8K|[0-9]{1,2}\+?|NEWS|FRAN[CÇ]AIS|ESP[AÑ]OL|РУССКИЙ|ARABIC)(.*)$", name, flags=re.I)
        if m_cctv:
            num = m_cctv.group(1).upper()
            if num in CCTV_NAMES:
                return f"CCTV-{num} {CCTV_NAMES[num]}"
            return f"CCTV-{num}"

        # 2. 规范化卫视
        for prov in SATELLITE_PROVINCES:
            if prov in name and "卫视" in name:
                norm_prov = "东方" if prov == "上海东方" else ("东南" if prov == "福建东南" else prov)
                return f"{norm_prov}卫视"

        # 3. 常见香港/台湾台统一
        if "翡翠台" in name:
            return "翡翠台"
        if "明珠台" in name:
            return "明珠台"
        if "凤凰卫视中文" in name or "凤凰中文" in name:
            return "凤凰中文台"
        if "凤凰卫视资讯" in name or "凤凰资讯" in name:
            return "凤凰资讯台"
        if "凤凰卫视香港" in name or "凤凰香港" in name:
            return "凤凰香港台"
        if "中天新闻" in name:
            return "中天新闻台"
        if "TVBS新闻" in name or "TVBS-NEWS" in name.upper():
            return "TVBS新闻台"

        # 去除末尾的 HD/高清/超清/标清
        name = re.sub(r"[\s\-_]*(HD|FHD|SD|高清|超清|标清)$", "", name, flags=re.I)
        return name.strip()

    @staticmethod
    def _classify_group(norm_name: str, orig_group: str) -> str:
        """智能分类到重点分组"""
        name_lower = norm_name.lower()
        orig_lower = orig_group.lower()

        # 1. 央视频道
        if (
            norm_name.startswith("CCTV")
            or "中央" in norm_name
            or any(k in norm_name for k in ["兵器科技", "风云剧场", "风云音乐", "风云足球", "第一剧场", "世界地理", "女性时尚", "早期教育", "高尔夫网球"])
        ):
            return "央视频道"

        # 2. 卫视频道
        if "卫视" in norm_name:
            return "卫视频道"

        # 3. 港澳台
        hk_tw_keywords = [
            "翡翠台", "明珠台", "tvb", "本港台", "凤凰", "中天", "tvbs",
            "东森", "年代", "三立", "民视", "台视", "中视", "华视",
            "澳视", "莲花", "星空", "美亚", "纬来", "香港", "台湾", "澳门"
        ]
        if any(k in name_lower for k in hk_tw_keywords) or any(k in orig_lower for k in ["港澳台", "香港", "台湾"]):
            return "港澳台"

        # 4. 体育频道
        sport_keywords = ["体育", "cctv-5", "五星体育", "广东体育", "劲爆体育", "咪咕", "espn", "fox", "nba", "eurosport", "足球", "网球", "篮球"]
        if any(k in name_lower for k in sport_keywords) or any(k in orig_lower for k in ["体育", "sport"]):
            return "体育频道"

        # 5. 影视轮播
        movie_keywords = ["电影", "影院", "剧场", "电视剧", "chc", "newtv", "ihot", "影迷", "大片", "经典", "影视"]
        if any(k in name_lower for k in movie_keywords) or any(k in orig_lower for k in ["影视", "电影", "电视剧", "newtv"]):
            return "影视轮播"

        # 6. 少儿动漫
        kids_keywords = ["少儿", "卡通", "动漫", "动画", "卡酷", "金鹰卡通", "嘉佳卡通", "宝贝"]
        if any(k in name_lower for k in kids_keywords) or any(k in orig_lower for k in ["少儿", "动漫", "卡通"]):
            return "少儿动漫"

        # 7. 地方频道
        provinces = [
            "北京", "天津", "河北", "山西", "内蒙", "辽宁", "吉林", "黑龙江", "上海",
            "江苏", "浙江", "安徽", "福建", "江西", "山东", "河南", "湖北", "湖南",
            "广东", "广西", "海南", "重庆", "四川", "贵州", "云南", "西藏", "陕西",
            "甘肃", "青海", "宁夏", "新疆"
        ]
        if any(p in norm_name for p in provinces) or any(p in orig_group for p in provinces) or "地方" in orig_group:
            return "地方频道"

        # 8. 网络特色
        if any(k in orig_lower for k in ["虎牙", "斗鱼", "快手", "酷狗", "b站", "网络", "轮播"]):
            return "网络特色"

        return "其他频道"


def fetch_source(src: Dict, timeout: int = 15) -> Tuple[str, str]:
    """多线程下载单个直播源，支持多线路 CDN/镜像自动容灾"""
    name = src["name"]
    urls = src.get("urls", [src.get("url")])
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36",
        "Accept": "*/*",
    }
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE

    for idx, url in enumerate(urls, 1):
        try:
            req = urllib.request.Request(url, headers=headers)
            with urllib.request.urlopen(req, timeout=timeout, context=ctx) as resp:
                data = resp.read().decode("utf-8", errors="ignore")
                if "#EXTM3U" in data:
                    line_cnt = sum(1 for l in data.splitlines() if l.startswith("#EXTINF:"))
                    print(f"[{time.strftime('%H:%M:%S')}] ✓ 源 [{name}] (线路 {idx}) 下载成功: 共 {line_cnt} 条直播流 ({len(data)} 字节)")
                    return name, data
        except Exception as e:
            print(f"[{time.strftime('%H:%M:%S')}] ⚠️ 源 [{name}] (线路 {idx}) 拉取重试: {e}")

    print(f"[{time.strftime('%H:%M:%S')}] ❌ 源 [{name}] 所有备用线路均拉取失败")
    return name, ""


def parse_m3u_text(text: str, source_name: str, weight: int) -> List[ChannelStream]:
    """解析单源的 M3U 文本为频道流对象列表"""
    streams: List[ChannelStream] = []
    lines = [l.strip() for l in text.splitlines() if l.strip()]

    current_extinf = ""
    for line in lines:
        if line.startswith("#EXTM3U") or line.startswith("#EXT-X-"):
            continue

        if line.startswith("#EXTINF:"):
            current_extinf = line
        elif line.startswith("http://") or line.startswith("https://") or line.startswith("rtmp://"):
            if current_extinf:
                # 检查广告关键词过滤
                combined_str = (current_extinf + " " + line).lower()
                if not any(kw.lower() in combined_str for kw in BLOCK_KEYWORDS):
                    stream = ChannelStream(current_extinf, line, source_name, weight)
                    streams.append(stream)
            current_extinf = ""
    return streams


def aggregate_all_sources(sources_data: List[Tuple[str, str, int]]) -> Dict[str, Dict[str, List[ChannelStream]]]:
    """
    按分类聚合所有源中的频道:
    返回字典结构: { category_name: { norm_channel_name: [ChannelStream, ...] } }
    """
    grouped_channels: Dict[str, Dict[str, List[ChannelStream]]] = defaultdict(lambda: defaultdict(list))
    seen_urls: Set[str] = set()

    for name, text, weight in sources_data:
        streams = parse_m3u_text(text, name, weight)
        for st in streams:
            # URL 全局去重，相同流地址只保留一次（权重更高的优先）
            if st.url not in seen_urls:
                seen_urls.add(st.url)
                grouped_channels[st.category][st.norm_name].append(st)

    # 对每个频道内的多路源按权重从高到低排序 (权重高者作为主力首选播放)
    for cat in grouped_channels:
        for ch_name in grouped_channels[cat]:
            grouped_channels[cat][ch_name].sort(key=lambda s: s.weight, reverse=True)

    return grouped_channels


def channel_sort_key(name: str):
    """排序权重：CCTV 编号升序 -> 4K/8K -> 央视特色 -> 一线卫视 -> 港澳台核心 -> 其他"""
    m = re.match(r"^CCTV[-_\s]*(4K|8K|[0-9]{1,2}\+?)", name, re.I)
    if m:
        num_str = m.group(1).upper()
        if num_str == "5+":
            return (0, 5.5, name)
        elif num_str == "4K":
            return (0, 40.0, name)
        elif num_str == "8K":
            return (0, 80.0, name)
        elif num_str.isdigit():
            return (0, float(num_str), name)
    elif name.startswith("CCTV") or "央视" in name:
        return (1, 0, name)

    top_satellites = [
        "北京卫视", "江苏卫视", "东方卫视", "浙江卫视", "湖南卫视", "广东卫视", "深圳卫视",
        "山东卫视", "安徽卫视", "天津卫视", "重庆卫视", "四川卫视", "湖北卫视", "河南卫视",
        "辽宁卫视", "黑龙江卫视", "江西卫视", "河北卫视", "东南卫视", "贵州卫视", "云南卫视",
        "广西卫视", "陕西卫视", "吉林卫视", "海南卫视", "宁夏卫视", "青海卫视", "新疆卫视",
        "西藏卫视", "兵团卫视", "内蒙古卫视"
    ]
    for idx, sat in enumerate(top_satellites):
        if sat in name:
            return (2, idx, name)

    top_hk = ["翡翠台", "明珠台", "无线新闻台", "J2", "凤凰中文台", "凤凰资讯台", "凤凰香港台", "中天新闻台", "TVBS新闻台"]
    for idx, hk in enumerate(top_hk):
        if hk in name:
            return (3, idx, name)

    return (4, 999, name)


def generate_live_m3u(grouped_channels: Dict[str, Dict[str, List[ChannelStream]]]) -> str:
    """生成 live.m3u: 全量标准聚合版 (多源按权重排序融合)"""
    lines = [HEADER_TEMPLATE.strip()]

    for cat in GROUP_ORDER:
        if cat not in grouped_channels:
            continue
        channels_dict = grouped_channels[cat]
        # 对频道名根据编号与影响力智能排序
        sorted_ch_names = sorted(channels_dict.keys(), key=channel_sort_key)

        for ch_name in sorted_ch_names:
            streams = channels_dict[ch_name]
            best = streams[0]
            for st in streams:
                attrs = []
                if best.tvg_id:
                    attrs.append(f'tvg-id="{best.tvg_id}"')
                attrs.append(f'tvg-name="{ch_name}"')
                if best.tvg_logo:
                    attrs.append(f'tvg-logo="{best.tvg_logo}"')
                attrs.append(f'group-title="{cat}"')

                attr_str = " ".join(attrs)
                lines.append(f"#EXTINF:-1 {attr_str},{ch_name}")
                lines.append(st.url)

    return "\n".join(lines) + "\n"


def generate_live_lite_m3u(grouped_channels: Dict[str, Dict[str, List[ChannelStream]]]) -> str:
    """生成 live_lite.m3u: 精选极速版 (核心分类，每频道优选前4条高品质线路)"""
    lines = [HEADER_TEMPLATE.strip()]
    core_categories = ["央视频道", "卫视频道", "港澳台", "体育频道", "影视轮播", "少儿动漫"]

    for cat in core_categories:
        if cat not in grouped_channels:
            continue
        channels_dict = grouped_channels[cat]
        sorted_ch_names = sorted(channels_dict.keys(), key=channel_sort_key)

        for ch_name in sorted_ch_names:
            streams = channels_dict[ch_name]
            best = streams[0]
            # 最多保留前 4 条高品质线路
            for st in streams[:4]:
                attrs = []
                if best.tvg_id:
                    attrs.append(f'tvg-id="{best.tvg_id}"')
                attrs.append(f'tvg-name="{ch_name}"')
                if best.tvg_logo:
                    attrs.append(f'tvg-logo="{best.tvg_logo}"')
                attrs.append(f'group-title="{cat}"')

                attr_str = " ".join(attrs)
                lines.append(f"#EXTINF:-1 {attr_str},{ch_name}")
                lines.append(st.url)

    return "\n".join(lines) + "\n"


def generate_live_named_m3u(grouped_channels: Dict[str, Dict[str, List[ChannelStream]]]) -> str:
    """生成 live_named.m3u: 来源标注版 (台名后缀增加 [来源] 方便测速排查)"""
    lines = [HEADER_TEMPLATE.strip()]

    for cat in GROUP_ORDER:
        if cat not in grouped_channels:
            continue
        channels_dict = grouped_channels[cat]
        sorted_ch_names = sorted(channels_dict.keys(), key=channel_sort_key)

        for ch_name in sorted_ch_names:
            streams = channels_dict[ch_name]
            best = streams[0]
            for st in streams:
                attrs = []
                if best.tvg_id:
                    attrs.append(f'tvg-id="{best.tvg_id}"')
                attrs.append(f'tvg-name="{ch_name}"')
                if best.tvg_logo:
                    attrs.append(f'tvg-logo="{best.tvg_logo}"')
                attrs.append(f'group-title="{cat}"')

                attr_str = " ".join(attrs)
                display_name = f"{ch_name} [{st.source_name}]"
                lines.append(f"#EXTINF:-1 {attr_str},{display_name}")
                lines.append(st.url)

    return "\n".join(lines) + "\n"


def main():
    parser = argparse.ArgumentParser(description="IPTV 5大核心源深度抓取聚合工具")
    parser.add_argument("--output-dir", default="./", help="生成 M3U 文件的目标目录 (默认当前目录)")
    parser.add_argument("--timeout", type=int, default=15, help="网络请求超时时间 (秒)")
    args = parser.parse_args()

    out_dir = Path(args.output_dir).expanduser().resolve()
    out_dir.mkdir(parents=True, exist_ok=True)

    print("=" * 60)
    print(" 开始并发抓取 IPTV 5 大核心上游直播源")
    print(f" 输出目录: {out_dir}")
    print("=" * 60)

    # 1. 并发抓取
    source_results = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=len(SOURCES)) as executor:
        future_to_src = {executor.submit(fetch_source, src, args.timeout): src for src in SOURCES}
        for future in concurrent.futures.as_completed(future_to_src):
            src = future_to_src[future]
            try:
                name, text = future.result()
                if text:
                    source_results.append((name, text, src["weight"]))
            except Exception as e:
                print(f"抓取异常: {src['name']} - {e}")

    if not source_results:
        print("❌ 错误: 未抓取到任何有效的直播源数据，退出！", file=sys.stderr)
        sys.exit(1)

    # 2. 深度聚合与去重
    print(f"\n[{time.strftime('%H:%M:%S')}] 正在进行频道规范化、多源融合与去重...")
    grouped = aggregate_all_sources(source_results)

    total_channels = sum(len(chs) for chs in grouped.values())
    total_streams = sum(sum(len(sts) for sts in chs.values()) for chs in grouped.values())
    print(f"[{time.strftime('%H:%M:%S')}] ✓ 聚合完成: 涵盖 {len(grouped)} 个分类，共 {total_channels} 个独立频道，{total_streams} 条优质直播流")

    for cat in GROUP_ORDER:
        if cat in grouped:
            c_cnt = len(grouped[cat])
            s_cnt = sum(len(sts) for sts in grouped[cat].values())
            print(f"   - {cat:10s}: {c_cnt:4d} 个频道 ({s_cnt:4d} 条线路)")

    # 3. 生成 3 种规格文件
    live_path = out_dir / "live.m3u"
    lite_path = out_dir / "live_lite.m3u"
    named_path = out_dir / "live_named.m3u"

    print(f"\n[{time.strftime('%H:%M:%S')}] 正在写入发布文件...")
    live_content = generate_live_m3u(grouped)
    live_path.write_text(live_content, encoding="utf-8")
    print(f"  ✓ 标准全量聚合版: {live_path} ({len(live_content.splitlines())} 行, {len(live_content)} 字节)")

    lite_content = generate_live_lite_m3u(grouped)
    lite_path.write_text(lite_content, encoding="utf-8")
    print(f"  ✓ 精选极速版:     {lite_path} ({len(lite_content.splitlines())} 行, {len(lite_content)} 字节)")

    named_content = generate_live_named_m3u(grouped)
    named_path.write_text(named_content, encoding="utf-8")
    print(f"  ✓ 来源标注版:     {named_path} ({len(named_content.splitlines())} 行, {len(named_content)} 字节)")

    print("\n" + "=" * 60)
    print(" 全部 M3U 聚合与生成任务圆满完成！")
    print("=" * 60)


if __name__ == "__main__":
    main()
