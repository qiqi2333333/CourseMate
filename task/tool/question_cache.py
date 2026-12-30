"""本地题库缓存：缓存 AI 已回答过的题目，重复题目直接复用答案，避免浪费 Token。

设计要点：
- 缓存键 = sha256(题型 + 归一化题干 + 归一化选项集合)，忽略序号/全半角/多余空白；
- 存「答案选项文本」而非仅字母：若再次遇到时选项顺序被平台打乱，仍能把答案映射回
  当前正确的选项字母；映射失败则视为未命中，交由 AI 重新作答；
- 只缓存 AI 成功返回的答案，不缓存随机兜底答案；
- 内存缓存 + 按文件 mtime 失效 + 批量 flush：一次答题查询 N 题不再产生 N 次磁盘读写；
- 原子写盘 + 线程锁，GUI 与 worker 并发读取不会读到半个 JSON 文件。
"""
import hashlib
import json
import os
import re
import threading
import time

_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
CACHE_PATH = os.path.join(_ROOT, 'task', 'tool', 'question_cache.json')

_LOCK = threading.RLock()
_MEM = None            # dict: key -> entry（进程内缓存）
_MEM_MTIME = None      # 对应磁盘文件 mtime；None 表示尚未加载
_DIRTY_HITS = 0        # 内存中累计的命中次数变更；达到阈值或 flush() 时落盘


def _norm_space(s):
    s = str(s or '').replace('\xa0', ' ').replace('　', ' ')
    return re.sub(r'\s+', ' ', s).strip()


def clean_title(title):
    s = _norm_space(title)
    # 去掉开头【单选题】/ [单选题] 等题型标签
    s = re.sub(r'^\s*【[^】]{1,12}】\s*', '', s)
    s = re.sub(r'^\s*\[[^\]]{1,16}\]\s*', '', s)
    # 去掉开头题号：(1) （1） 1. 1、 12.
    s = re.sub(r'^\s*(?:\(\d{1,3}\)|（\d{1,3}）|\d{1,3}\s*[\.、])\s*', '', s)
    return s.strip().lower()


def clean_option(opt):
    s = _norm_space(opt)
    # 仅去除明确的字母前缀（A. / A、 / A: / A 空格），不误伤 Apple 这类英文词
    s = re.sub(r'^[A-Ha-h]\s*[\.、:：]\s*', '', s)
    s = re.sub(r'^[A-Ha-h]\s{1,3}(?=\S)', '', s)
    return s.strip().lower()


def make_key(qtype, title, options=None):
    qtype = _norm_space(qtype)
    t = clean_title(title)
    opts = sorted(clean_option(o) for o in (options or []) if _norm_space(o))
    raw = qtype + '\x1f' + t + '\x1f' + '\x1f'.join(opts)
    return hashlib.sha256(raw.encode('utf-8')).hexdigest()


def _file_mtime():
    try:
        return os.path.getmtime(CACHE_PATH)
    except OSError:
        return None


def _read_disk():
    if not os.path.exists(CACHE_PATH):
        return {}
    try:
        with open(CACHE_PATH, 'r', encoding='utf-8') as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _write_disk(data):
    os.makedirs(os.path.dirname(CACHE_PATH), exist_ok=True)
    tmp = CACHE_PATH + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.replace(tmp, CACHE_PATH)
    global _MEM_MTIME, _MEM, _DIRTY_HITS
    _MEM = data
    _MEM_MTIME = _file_mtime()
    _DIRTY_HITS = 0


def _load_locked():
    """返回内存中的缓存 dict；文件被其它进程（如 GUI 清空）修改时自动重新加载。"""
    global _MEM, _MEM_MTIME, _DIRTY_HITS
    mtime = _file_mtime()
    if _MEM is None or mtime != _MEM_MTIME:
        _MEM = _read_disk()
        _MEM_MTIME = mtime
        _DIRTY_HITS = 0
    return _MEM


def flush():
    """把内存中的命中次数等变更落盘（无变更时不写盘）。"""
    global _DIRTY_HITS
    with _LOCK:
        if _MEM is not None and _DIRTY_HITS > 0:
            _load_locked()  # 若外部已清空/修改缓存，先同步磁盘状态
            if _MEM:
                try:
                    _write_disk(_MEM)
                except Exception:
                    pass
            _DIRTY_HITS = 0


def _letters_for_texts(answer_texts, options):
    """把缓存的答案文本映射回当前选项列表的字母。全部匹配上才返回列表，否则 None。"""
    letters = []
    clean_opts = [clean_option(o) for o in options]
    for target in answer_texts:
        found_idx = None
        for i, co in enumerate(clean_opts):
            if co == target:
                found_idx = i
                break
        if found_idx is None:
            t_compact = re.sub(r'\W+', '', target)
            for i, co in enumerate(clean_opts):
                c_compact = re.sub(r'\W+', '', co)
                if t_compact and (t_compact in c_compact or c_compact in t_compact):
                    found_idx = i
                    break
        if found_idx is None or found_idx >= 26:
            return None
        letters.append(chr(ord('A') + found_idx))
    return letters or None


def lookup(qtype, title, options=None):
    """查询缓存；命中返回当前选项对应的字母列表（或简答文本列表），未命中返回 None。"""
    global _DIRTY_HITS
    if not title:
        return None
    key = make_key(qtype, title, options)
    with _LOCK:
        data = _load_locked()
        entry = data.get(key)
        if not isinstance(entry, dict):
            return None
        answer_texts = entry.get('answer_texts') or []
        ans = None
        if options and answer_texts and entry.get('has_options', True):
            ans = _letters_for_texts(answer_texts, options)
        elif entry.get('answer'):
            ans = list(entry['answer'])
        if not ans:
            return None
        entry['hits'] = int(entry.get('hits') or 0) + 1
        entry['last_hit_at'] = time.strftime('%Y-%m-%d %H:%M:%S')
        _DIRTY_HITS += 1
        if _DIRTY_HITS >= 20:
            try:
                _write_disk(data)
            except Exception:
                pass
        return ans


def save(qtype, title, options, answer_letters):
    """保存 AI 答案（answer_letters 为 ['B'] / ['A','C'] 形式；简答可传文本列表）。"""
    if not title or not answer_letters:
        return False
    answer_letters = [str(a).strip() for a in answer_letters if str(a).strip()]
    if not answer_letters:
        return False
    opts = list(options or [])
    answer_texts = []
    if opts and all(re.fullmatch(r'[A-Za-z]', a) for a in answer_letters):
        for a in answer_letters:
            idx = ord(a.upper()) - ord('A')
            if 0 <= idx < len(opts):
                answer_texts.append(clean_option(opts[idx]))
    has_options = bool(opts and answer_texts)
    key = make_key(qtype, title, opts)
    with _LOCK:
        data = _load_locked()
        old = data.get(key) or {}
        data[key] = {
            'qtype': _norm_space(qtype),
            'title': _norm_space(re.sub(r'^\s*【[^】]{1,12}】\s*', '', str(title))),
            'options': [_norm_space(o) for o in opts],
            'answer_texts': answer_texts,
            'has_options': has_options,
            'answer': answer_letters,
            'created_at': old.get('created_at') or time.strftime('%Y-%m-%d %H:%M:%S'),
            'updated_at': time.strftime('%Y-%m-%d %H:%M:%S'),
            'hits': int(old.get('hits') or 0),
        }
        try:
            _write_disk(data)
            return True
        except Exception:
            return False


def list_items():
    with _LOCK:
        data = _load_locked()
    items = [v for v in data.values() if isinstance(v, dict)]
    items.sort(key=lambda x: x.get('updated_at') or x.get('created_at') or '', reverse=True)
    return items


def clear():
    global _MEM, _MEM_MTIME, _DIRTY_HITS
    with _LOCK:
        n = len(_load_locked())
        try:
            if os.path.exists(CACHE_PATH):
                os.remove(CACHE_PATH)
        except Exception:
            return 0
        _MEM = None
        _MEM_MTIME = None
        _DIRTY_HITS = 0
        return n
