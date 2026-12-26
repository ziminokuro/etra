import json
import re
import sqlite3
import threading
from collections import OrderedDict
from dataclasses import dataclass, field
from pathlib import Path

from . import config

_WORD_RE = re.compile(r"^[a-zA-Z][a-zA-Z0-9'\-\.]*$")


@dataclass
class DictLookup:
    db_path: str = str(config.ECDICT_DB)
    cache_size: int = config.CACHE_LIMIT
    _conn: sqlite3.Connection = field(default=None, init=False, repr=False)
    _lock: threading.Lock = field(default_factory=threading.Lock, init=False, repr=False)
    _cache: OrderedDict[str, dict | None] = field(default_factory=OrderedDict, init=False, repr=False)

    def _connect(self):
        if self._conn is None:
            # Windows 会在以可写方式打开 LZX 文件时将其解压。URI 需转义路径中的 #、% 等字符。
            uri = Path(self.db_path).resolve().as_uri() + "?mode=ro"
            conn = sqlite3.connect(uri, uri=True, check_same_thread=False)
            # 大词典以随机读为主，按需映射最多 1 GiB，不预读整库。
            conn.execute("PRAGMA mmap_size=1073741824")
            self._conn = conn
        return self._conn

    def is_ready(self) -> bool:
        return self._conn is not None or Path(self.db_path).is_file()

    def query(self, word: str) -> dict | None:
        """精确查词。返回 {word, phonetic, translation, pos, collins, oxford, tag, bnc, frq, exchange, detail} 或 None。"""
        word = (word or "").strip().lower()
        if not _WORD_RE.match(word):
            return None
        # None 也缓存，用成员判断区分“未查询”和“查过但未收录”。
        with self._lock:
            if word in self._cache:
                self._cache.move_to_end(word)
                return self._cache[word]
            entry = self._query_db(word)
            if self.cache_size > 0:
                self._cache[word] = entry
                if len(self._cache) > self.cache_size:
                    self._cache.popitem(last=False)
            return entry

    def _query_db(self, word: str) -> dict | None:
        row = self._connect().execute(
            "SELECT word, phonetic, translation, pos, collins, oxford, tag, bnc, frq, exchange, detail "
            "FROM stardict WHERE word = ?",
            (word,),
        ).fetchone()
        if row is None:
            return None
        keys = ("word", "phonetic", "translation", "pos", "collins", "oxford",
                "tag", "bnc", "frq", "exchange", "detail")
        entry = dict(zip(keys, row))
        if entry.get("detail"):
            try:
                entry["detail"] = json.loads(entry["detail"])
            except (json.JSONDecodeError, TypeError):
                entry["detail"] = None
        entry["translation"] = (entry.get("translation") or "").replace("\x0f", "\n")
        return entry

    def suggest(self, prefix: str, limit: int = 10) -> list[str]:
        """前缀联想：利用 nocase 索引做 >= 范围扫描，按前缀过滤，越过前缀区间即停。"""
        prefix = (prefix or "").strip().lower()
        if not prefix:
            return []
        plen = len(prefix)
        out: list[str] = []
        with self._lock:
            conn = self._connect()
            for (w,) in conn.execute(
                "SELECT word FROM stardict WHERE word >= ? ORDER BY word COLLATE nocase",
                (prefix,),
            ):
                lw = w.lower()
                if lw.startswith(prefix):
                    out.append(w)
                    if len(out) >= limit:
                        break
                elif lw[:plen] > prefix:
                    break  # 已扫过该前缀的连续区间（排序与 nocase 一致）
        return out
