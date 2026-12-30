# -*- coding: utf-8 -*-
"""章节页面内容识别（V6）

旧逻辑只在 `iframe#iframe` 的“第一层”里查固定 class，且把测验 iframe 的
`v=2025-1028-1629` 写死。前端一改版本号 / 课程模板一换层数，就会出现：

    * “该页面无法识别”
    * “章节测验无法识别”
    * “只识别到第 2 题”（第一题 class 带附加属性）

本模块递归扫描所有 iframe，按“元素特征 + iframe src 特征”双重判断内容类型，
并在识别失败时自动保存现场快照（HTML / frame 列表 / 截图），方便定位具体课程。
"""
from __future__ import annotations

import os
import time
from datetime import datetime

from core.pw_shim import By

from task.tool import color
from core.run_log import log_action, log_event, log_exception
from task.tool.frames import (
    QUESTION_SELECTOR,
    has_questions,
    no_implicit_wait,
    reset,
    scan_frames,
    _frame_id,
    _frame_name,
    _frame_src,
    _norm_src,
)

# 内容类型 -> 元素选择器（按优先级）
CONTENT_SELECTORS = {
    "视频": (
        '[class="ans-attach-online ans-insertvideo-online"]',
        '[class*="insertvideo"]',
        '.vjs-big-play-button',
        'video',
    ),
    "ppt": (
        '[class="ans-attach-online insertdoc-online-ppt"]',
        '[class="ans-attach-online insertdoc-online-pdf"]',
        '[class*="insertdoc-online-ppt"]',
        '[class*="insertdoc-online-pdf"]',
        '#panView',
        'iframe[src*="insertdoc"]',
        'iframe[src*="pptx"]',
    ),
    "测验": (
        QUESTION_SELECTOR,
        'iframe[src*="/ananas/modules/work/"]',
        'iframe[src*="doHomeWorkNew"]',
        'iframe[src*="/api/work"]',
        'iframe[src*="selectWorkQuestionYiPiYue"]',
    ),
    "直播": (
        'iframe[src*="/ananas/modules/live/"]',
        '[class*="live-player"]',
        '[class*="livePlayer"]',
    ),
    "讨论": (
        'iframe[src*="/ananas/modules/insertbbs/"]',
        '[class*="insertbbs"]',
    ),
    "音频": (
        '[class="ans-attach-online ans-insertaudio"]',
        '[class*="insertaudio"]',
        'audio',
    ),
    "阅读": (
        '[class="ans-attach-online ans-book"]',
        'iframe[src*="/ananas/modules/read/"]',
        'iframe[name="bookifame"]',
    ),
}

# iframe src -> 内容类型
SRC_TYPES = {
    "测验": ("ananas/modules/work", "work/index.html", "dohomeworknew", "work/dohomework",
             "api/work", "selectworkquestionyipiyue"),
    "视频": ("ananas/modules/insertvideo", "insertvideo", "modules/video"),
    "ppt": ("ananas/modules/insertdoc", "insertdoc", "pptx", "modules/pdf",
            "modules/ppt"),
    "直播": ("ananas/modules/live", "modules/live"),
    "讨论": ("ananas/modules/insertbbs", "insertbbs", "modules/insertbbs"),
    "音频": ("ananas/modules/insertaudio", "insertaudio", "modules/audio"),
    "阅读": ("ananas/modules/read", "read/indexv2", "bookifame", "modules/read"),
}

# 模块 iframe src 中的模块名 -> 内容类型（兼容 ?v=... 变化）
MODULE_TYPE = {
    "video": "视频",
    "insertvideo": "视频",
    "work": "测验",
    "pdf": "ppt",
    "ppt": "ppt",
    "insertdoc": "ppt",
    "live": "直播",
    "insertbbs": "讨论",
    "audio": "音频",
    "insertaudio": "音频",
    "read": "阅读",
}

# 新版“整页内联”模板：没有 iframe，正文直接渲染在页面里
INLINE_SELECTORS = (
    "#mainid .article",
    "#mainid .article-content",
    ".article-content",
    ".readInfo",
    ".mark_item",
    "#content .article",
)


def _inline_text(driver):
    """返回 (selector, 可见文本长度)，用于识别无 iframe 的内联正文页。"""
    for sel in INLINE_SELECTORS:
        try:
            els = driver.find_elements(By.CSS_SELECTOR, sel)
        except Exception:
            continue
        for el in els:
            try:
                if el.is_displayed() and len((el.text or "").strip()) >= 40:
                    return sel, len(el.text.strip())
            except Exception:
                continue
    return "", 0


def _module_from_src(src):
    s = _norm_src(src)
    if "/ananas/modules/" not in s:
        return ""
    tail = s.split("/ananas/modules/", 1)[-1].split("/", 1)[0].split("?", 1)[0]
    return MODULE_TYPE.get(tail, "")


_PROBE_JS = r"""
const sels = {
  '视频': '[class*="insertvideo"], .vjs-big-play-button, video',
  'ppt': '[class*="insertdoc-online-ppt"], [class*="insertdoc-online-pdf"], #panView, iframe[src*="insertdoc"], iframe[src*="pptx"]',
  '测验': '.singleQuesId, [class*="singleQuesId"], .questionLi, [class*="questionLi"], .TiMu, [class*="TiMu"], iframe[src*="/ananas/modules/work/"], iframe[src*="doHomeWorkNew"], iframe[src*="/api/work"]',
  '直播': 'iframe[src*="/ananas/modules/live/"], [class*="live-player"], [class*="livePlayer"]',
  '讨论': 'iframe[src*="/ananas/modules/insertbbs/"], [class*="insertbbs"]',
  '音频': '[class*="insertaudio"], audio',
  '阅读': '[class*="ans-book"], iframe[src*="/ananas/modules/read/"], iframe[name="bookifame"]'
};
const out = {};
for (const name in sels) {
  try {
    const els = document.querySelectorAll(sels[name]);
    if (els.length) out[name] = {selector: sels[name], count: els.length};
  } catch (e) {}
}
const modMap = {video:'视频', insertvideo:'视频', work:'测验', pdf:'ppt', ppt:'ppt',
                insertdoc:'ppt', live:'直播', insertbbs:'讨论', audio:'音频',
                insertaudio:'音频', read:'阅读'};
try {
  // 「章节知识图谱」任务点卡片：按文本识别（不依赖固定 class）
  for (const e of document.querySelectorAll('div, a, li, section')) {
    const t = (e.innerText || '').trim();
    if (t.indexOf('章节知识图谱') >= 0 && t.length < 80) {
      if (!out['章节知识图谱']) out['章节知识图谱'] = {selector: 'text:章节知识图谱', count: 1};
      break;
    }
  }
} catch (e) {}
try {
  for (const f of document.querySelectorAll('iframe')) {
    const src = (f.getAttribute('src') || '').toLowerCase();
    const key = '/ananas/modules/';
    if (src.indexOf(key) >= 0) {
      const tail = src.split(key)[1].split('/')[0].split('?')[0];
      const t = modMap[tail];
      if (t && !out[t]) out[t] = {selector: 'iframe[src*="' + tail + '"]',
                                  count: 1, src: src.slice(0, 200)};
    }
  }
} catch (e) {}
return out;
"""


def _probe_current(driver):
    """探测当前文档包含的内容类型（优先一次 JS，失败再回退 Selenium）。

    旧实现每个 frame 要发几十次 find_elements，一次页面识别可能 5-10 秒；
    这里一个 execute_script 就完成元素 + iframe src 探测，识别速度约提升一个数量级。
    """
    try:
        result = driver.execute_script(_PROBE_JS)
        if isinstance(result, dict):
            return result or None
    except Exception:
        pass
    # 回退：旧逐选择器方式
    found = {}
    for name, selectors in CONTENT_SELECTORS.items():
        for sel in selectors:
            try:
                els = driver.find_elements(By.CSS_SELECTOR, sel)
            except Exception:
                continue
            if els:
                found[name] = {"selector": sel, "count": len(els)}
                break
    return found or None


def _merge(found, extra, where):
    for name, info in (extra or {}).items():
        if name not in found:
            merged = dict(info)
            merged["where"] = where
            found[name] = merged


def detect_page(driver, max_depth: int = 4, debug_on_empty: bool = True):
    """扫描整页（含所有 iframe），返回 (found, frames)。

    found: {"视频": {"selector":..., "count":..., "where":[...]}, ...}
    frames: scan_frames 的原始结果，用于日志/debug。
    """
    found = {}
    with no_implicit_wait(driver):
        reset(driver)
        try:
            _merge(found, _probe_current(driver), "top")
        except Exception as e:
            log_action("page", "探测顶层文档失败", error=str(e))
        try:
            infos = scan_frames(driver, max_depth=max_depth, probe=_probe_current)
        except Exception as e:
            infos = []
            log_exception("page", "递归扫描 frame 失败", e)
        for info in infos:
            _merge(found, info.get("probe"), info.get("path"))
            src = _norm_src(info.get("src"))
            mod_type = _module_from_src(src)
            if mod_type and mod_type not in found:
                found[mod_type] = {"selector": f'iframe[src*="{mod_type}"]',
                                   "count": 0, "where": info.get("path"),
                                   "src": info.get("src")}
            for name, keys in SRC_TYPES.items():
                if name not in found and any(k in src for k in keys):
                    found[name] = {"selector": CONTENT_SELECTORS[name][0],
                                   "count": 0, "where": info.get("path"),
                                   "src": info.get("src")}
        reset(driver)

    # 输出“实际识别到了什么/用的哪个选择器/frame 路径”
    for name, info in found.items():
        log_action("page", f"识别到内容类型：{name}",
                   selector=info.get("selector"),
                   count=info.get("count"),
                   frame=info.get("where"),
                   src=(info.get("src") or "")[:120])
    log_action("page", "页面扫描完成",
               types=list(found.keys()) or ["未识别"],
               frames=len(infos))
    if not found:
        try:
            inline_sel, inline_len = _inline_text(driver)
            if not inline_sel:
                try:
                    body_text = (driver.find_element(By.TAG_NAME, "body").text or "").strip()
                    if len(body_text) >= 300:
                        inline_sel, inline_len = "body", len(body_text)
                except Exception:
                    pass
            log_action("page", "未识别到标准模块，内联正文探测",
                       selector=inline_sel or "-", text_len=inline_len,
                       url=_safe_url(driver))
            # 低置信度兜底：没有 #iframe / 任务点/模块 iframe，但有一段
            # 明显的正文（新版“整页内联阅读”模板）。标记为“文本”，
            # 由 main.run 滚动后继续下一页，不再报“完全无法识别”。
            has_iframe = bool(driver.find_elements(By.ID, "iframe"))
            has_task = False
            for sel in ('.ans-attach-online', '[class*="ans-job-icon"]',
                        'iframe[src*="/ananas/modules/"]'):
                try:
                    if driver.find_elements(By.CSS_SELECTOR, sel):
                        has_task = True
                        break
                except Exception:
                    continue
            if inline_sel and inline_len >= 150 and not has_iframe and not has_task:
                found["文本"] = {"selector": inline_sel, "count": inline_len,
                                 "where": "top", "confidence": "low"}
                log_action("page", "低置信度识别为内联正文页",
                           selector=inline_sel, text_len=inline_len)
        except Exception:
            pass
    if not found and debug_on_empty:
        try:
            base = save_debug_snapshot(driver, infos, reason="页面无法识别")
            log_action("page", "已保存页面快照", path=base)
        except Exception as e:
            log_exception("page", "保存页面快照失败", e)
    return found, infos


def _safe_url(driver):
    try:
        return (driver.current_url or "")[:300]
    except Exception:
        return ""


def describe_frames(infos, limit: int = 12):
    """把 frame 列表压缩成一行行日志文本。"""
    lines = []
    for info in (infos or [])[:limit]:
        path = "/".join(str(p.get("index")) for p in (info.get("path") or [])) or "top"
        src = (info.get("src") or "")[:110]
        probe = info.get("probe") or {}
        probe_txt = ",".join(probe.keys()) if isinstance(probe, dict) and probe else "-"
        lines.append(f"  frame[{path}] id={info.get('id') or '-'} 内容={probe_txt} src={src or '-'}")
    if infos and len(infos) > limit:
        lines.append(f"  ... 其余 {len(infos) - limit} 个 frame 省略")
    return "\n".join(lines)


def save_debug_snapshot(driver, infos=None, reason="页面无法识别"):
    """把当前页面现场写入 logs/debug/，用于排查“某课程识别不了”。

    即使截图/frame 读取失败，也一定尽量写出顶层 URL、标题、frame 列表和
    可见文本，避免出现“提示已保存但目录里什么都没有”。
    """
    debug_dir = os.path.abspath(os.path.join("logs", "debug"))
    try:
        os.makedirs(debug_dir, exist_ok=True)
    except Exception as e:
        log_exception("page", "创建 logs/debug 失败", e, path=debug_dir)
        return ""
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    base = os.path.join(debug_dir, f"{stamp}_页面快照")
    errors = []
    try:
        with open(base + ".txt", "w", encoding="utf-8", errors="replace") as f:
            f.write(f"时间: {datetime.now():%Y-%m-%d %H:%M:%S}\n")
            f.write(f"原因: {reason}\n")
            try:
                f.write(f"URL: {driver.current_url}\n")
                f.write(f"标题: {driver.title}\n")
            except Exception as e:
                errors.append(f"读取 URL/标题失败: {e}")
            f.write("\nframe 列表:\n")
            f.write(describe_frames(infos or [], limit=80))
            f.write("\n\n顶层 iframe/src:\n")
            try:
                for idx, fr in enumerate(driver.find_elements(By.TAG_NAME, "iframe")):
                    f.write(f"  [{idx}] id={_frame_id(fr) or '-'} "
                            f"name={_frame_name(fr) or '-'} "
                            f"src={_frame_src(fr)[:300]}\n")
            except Exception as e:
                errors.append(f"读取顶层 iframe 失败: {e}")
            f.write("\n顶层可见文本（前 2000 字）:\n")
            try:
                body = driver.find_element(By.TAG_NAME, "body").text or ""
                f.write(body[:2000] + "\n")
            except Exception as e:
                errors.append(f"读取正文失败: {e}")
            if errors:
                f.write("\n快照过程中的错误:\n")
                for e in errors:
                    f.write("  " + e + "\n")
    except Exception as e:
        log_exception("page", "写页面快照 txt 失败", e, path=base + ".txt")

    # 顶层 HTML
    try:
        html = driver.page_source or ""
        with open(base + "_top.html", "w", encoding="utf-8", errors="replace") as f:
            f.write(html[:2_000_000])
        log_action("page", "保存顶层 HTML", path=base + "_top.html", size=len(html))
    except Exception as e:
        log_exception("page", "保存顶层 HTML 失败", e)

    # 截图
    try:
        driver.save_screenshot(base + ".png")
        log_action("page", "保存页面截图", path=base + ".png")
    except Exception as e:
        log_action("page", "页面截图失败（可忽略）", error=str(e))

    # 各 frame 的 HTML（最多 8 个）
    saved = 0
    try:
        reset(driver)
        for info in (infos or []):
            if saved >= 8:
                break
            try:
                from task.tool.frames import switch_frame_path
                if switch_frame_path(driver, info["path"]):
                    html = driver.page_source or ""
                    path_txt = "_".join(str(p.get("index")) for p in info["path"])
                    with open(f"{base}_frame_{path_txt}.html", "w", encoding="utf-8",
                              errors="replace") as f:
                        f.write(html[:1_500_000])
                    saved += 1
            except Exception as e:
                errors.append(f"保存 frame {info.get('path')} 失败: {e}")
                continue
        reset(driver)
    except Exception as e:
        log_exception("page", "保存 frame HTML 失败", e)

    print(color.yellow(f"已保存页面识别快照: {base}.*"), flush=True)
    return base


def page_message(driver, debug_on_empty=True):
    """兼容旧 main.py 的返回格式：{类型: selector}。"""
    found, infos = detect_page(driver, debug_on_empty=debug_on_empty)
    result = {name: info.get("selector") for name, info in found.items()}
    if not result:
        print(color.red("该页面无法识别（现场已写入 logs/debug）"), flush=True)
        log_action("page", "页面无法识别", frame_count=len(infos or []),
                   url=_safe_url(driver))
        detail = describe_frames(infos)
        if detail:
            print(color.yellow("已扫描到的 frame：\n" + detail), flush=True)
    else:
        print(color.green(f"该页面含有{list(result.keys())}"), flush=True)
        detail = describe_frames(infos, limit=6)
        if detail:
            print(color.yellow("frame 探测详情：\n" + detail), flush=True)
    return result
