"""语音朗读服务：进程内加载 gsv_tts（pip 包 gsv-tts-lite），懒加载模型。"""
import hashlib
import json
import logging
import os
import re
import shutil
import threading
import time
from contextlib import contextmanager
from pathlib import Path

from PySide6.QtCore import QObject, Signal

from config import ROOT, TTS_DIR

log = logging.getLogger("app.tts")

VOICE_REFS = ROOT / "voice_refs"                # 参考音频的本地副本（内容寻址）
INDEX_FILE = VOICE_REFS / "index.json"          # 原路径 → 副本文件名
FALLBACK_SPK = TTS_DIR / "examples" / "speaker.wav"
FALLBACK_PROMPT = TTS_DIR / "examples" / "prompt.wav"
FALLBACK_TEXT = TTS_DIR / "examples" / "prompt.txt"

# gsv_tts 初始化时若发现这些目录缺失会自动联网下载数 GB 的预训练包，这里先校验再加载
REQUIRED_MODEL_DIRS = ("chinese-hubert-base", "g2p", "sv")

_PRUNE_GRACE_S = 7 * 24 * 3600  # 不再被引用的副本保留这么多天后再删

_index_lock = threading.Lock()  # 备份和首次朗读可能同时访问 voice_refs/
_index_cache: dict | None = None
_source_stats: dict[str, tuple[int, int]] = {}  # 进程内复用已校验过的源文件


# ---------- 参考音频本地化 ----------
def _path_key(path) -> str:
    """源路径的规范化键（Windows 路径不区分大小写、斜杠方向不固定）。"""
    return os.path.normcase(os.path.abspath(str(path)))


def _load_index() -> dict:
    global _index_cache
    if _index_cache is None:
        _source_stats.clear()
        try:
            data = json.loads(INDEX_FILE.read_text(encoding="utf-8"))
            _index_cache = {str(k): str(v) for k, v in data.items()} if isinstance(data, dict) else {}
        except (OSError, ValueError):
            _index_cache = {}
    return _index_cache


@contextmanager
def _edit_index():
    """一次音色操作只落盘一次，避免每增加一条录音就重写整个索引。"""
    with _index_lock:
        index = _load_index()
        before = index.copy()
        try:
            yield
        finally:
            if index != before:
                _save_index(index)


def _save_index(index: dict):
    try:
        VOICE_REFS.mkdir(parents=True, exist_ok=True)
        tmp = INDEX_FILE.with_name(INDEX_FILE.name + ".tmp")
        tmp.write_text(json.dumps(index, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, INDEX_FILE)
    except OSError:
        log.exception("写入 voice_refs 索引失败")


def _localize(path) -> str | None:
    with _edit_index():
        return _localize_locked(path)


def _localize_locked(path) -> str | None:
    """参考音频 → voice_refs/ 中以内容哈希命名的副本（调用方需持有 _index_lock）。

    - 源文件还在：按内容哈希复制（同内容只存一份；源文件被改动会得到新副本），并登记到索引；
    - 源文件已删除/移动：按索引找回此前的副本。
    音色配置里保留的是原始路径（编辑时直观），但不会因原文件被清理而失效。"""
    src = Path(path)
    key = _path_key(path)
    index = _load_index()
    cached = index.get(key)
    copy = VOICE_REFS / cached if cached and Path(cached).name == cached else None
    try:
        stat = src.stat()
    except OSError:
        _source_stats.pop(key, None)
        return str(copy) if copy and copy.is_file() else None
    stamp = (stat.st_mtime_ns, stat.st_size)
    if copy and _source_stats.get(key) == stamp and copy.is_file():
        return str(copy)
    try:
        with src.open("rb") as f:
            h = hashlib.file_digest(f, "sha1")
    except OSError:
        log.warning("参考音频读取失败: %s", src)
        return str(copy) if copy and copy.is_file() else None
    dst = VOICE_REFS / (h.hexdigest()[:12] + src.suffix.lower())
    if not dst.is_file():
        try:
            VOICE_REFS.mkdir(parents=True, exist_ok=True)
            # 使用临时文件，退出或复制中断时不会留下看起来可用的半截音频。
            tmp = dst.with_suffix(dst.suffix + ".tmp")
            shutil.copyfile(src, tmp)
            os.replace(tmp, dst)
        except OSError:
            log.exception("参考音频复制失败: %s", src)
            return None
    _source_stats[key] = stamp
    index[key] = dst.name
    return str(dst)


def _prune_voice_refs(keep: set[str]):
    """删除不再被任何音色引用的副本，并清掉指向已不存在文件的索引项（调用方需持有 _index_lock）。

    副本有 7 天宽限期：配置读取偶发出错、或音色被误删后重建时，已有副本（可能是原文件
    被清理后的唯一留存）不会立刻被删掉。"""
    if VOICE_REFS.is_dir():
        now = time.time()
        for p in VOICE_REFS.iterdir():
            if p.name in keep or not re.fullmatch(r"[0-9a-f]{12}\.\w+", p.name) or not p.is_file():
                continue
            try:
                if now - p.stat().st_mtime < _PRUNE_GRACE_S:
                    continue
                p.unlink(missing_ok=True)
            except OSError:
                log.warning("无法删除过期的参考音频副本: %s", p)
    index = _load_index()
    stale = [key for key, name in index.items() if name not in keep and not (VOICE_REFS / name).is_file()]
    for key in stale:
        del index[key]
        _source_stats.pop(key, None)


def _backup_profiles_locked(profiles: list) -> dict[str, str]:
    """备份全部命名音色，避免用户在首次切换前清理了原始录音。"""
    paths = set()
    for profile in profiles:
        paths.update(profile.get("spk") or {})
        if prompt := profile.get("prompt"):
            paths.add(prompt)
    return {p: local for p in paths if (local := _localize_locked(p))}


def _desktop_tts(models_dir, use_bert):
    """延迟加载 gsv-tts-lite 0.4.7。只调整当前桌面实例，不修改共享安装。"""
    import gc

    import torch
    from gsv_tts import TTS

    class DesktopTTS(TTS):
        def _empty_cache(self):
            if self.tts_config.device.type != "cuda":
                return super()._empty_cache()
            # 上游每句都强制扫描整个 Python 堆。老年代由解释器正常调度，
            # 这里只清理新对象，仍按原流程释放未占用的 CUDA 缓存。
            gc.collect(0)
            torch.cuda.empty_cache()

    # 桌面逐句串行调用 infer，不使用四路批处理的 CUDA 图。
    return DesktopTTS(models_dir=models_dir, use_bert=use_bert, use_flash_attn=False,
                      gpt_cache=[(1, 512), (1, 768), (1, 1024)])


class VoiceEngine(QObject):
    status_changed = Signal(str)

    def __init__(self, cfg, parent=None):
        super().__init__(parent)
        self.cfg = cfg
        self._tts = None
        self._engine_gen = -1
        self._gen = 0
        self._gpt_key = None
        self._sovits_key = None
        self._voice = None                   # 当前配置的 (spk, prompt, text)
        self._lock = threading.RLock()       # 串行化加载和合成
        self._gen_lock = threading.Lock()    # 只保护代际与待加载音色，锁内不做 I/O

    def backup_profiles(self):
        """启动或编辑音色后由工作线程调用，不加载模型，也不影响在途朗读。"""
        with _edit_index():
            refs = _backup_profiles_locked(self.cfg.voice_profiles)
            _prune_voice_refs({Path(p).name for p in refs.values()})

    def _resolve_voice(self):
        """优先使用当前命名音色，不可用时尝试读取本地示例录音。"""
        name = (self.cfg.current_voice or "").strip()
        for profile in self.cfg.voice_profiles if name else ():
            if profile.get("name") != name:
                continue
            with _edit_index():
                refs = _backup_profiles_locked([profile])
            spk = {}
            for path, weight in (profile.get("spk") or {}).items():
                if path in refs and weight:
                    # 来自不同路径的相同录音共用一个副本，混合权重需要相加。
                    local = refs[path]
                    spk[local] = spk.get(local, 0.0) + float(weight)
            prompt = refs.get(profile.get("prompt"))
            if spk and prompt:
                log.info("音色配置已加载: %s", name)
                return spk, prompt, (profile.get("prompt_text") or "").strip()
            log.warning("音色配置「%s」缺少参考音频，尝试本地示例音色", name)
            break
        if FALLBACK_SPK.is_file() and FALLBACK_PROMPT.is_file():
            try:
                text = FALLBACK_TEXT.read_text(encoding="utf-8-sig").strip()
            except FileNotFoundError:
                text = ""
            except (OSError, UnicodeError):
                log.warning("无法读取本地示例音色的提示文本")
                text = ""
            return {str(FALLBACK_SPK): 1.0}, str(FALLBACK_PROMPT), text
        return None

    def load_voice(self) -> bool:
        """显式刷新音色，不加载模型。配置在读取期间变化时丢弃过期结果。"""
        with self._gen_lock:
            gen = self._gen
        voice = self._resolve_voice()
        with self._gen_lock:
            if self._gen != gen:
                return False
            self._gen += 1
            self._voice = voice
        return voice is not None

    def reload(self):
        """GUI 线程只标记缓存过期，下次朗读再读取音频、构建引擎。"""
        with self._gen_lock:
            self._gen += 1
            self._voice = None
        self.status_changed.emit("未加载")

    def _check_models(self) -> tuple[str, str, str]:
        """先校验再导入推理包，防止缺少基础模型时触发自动下载。"""
        models_dir = Path(self.cfg.tts_models_dir)

        def weight(custom: str, default: str) -> str:
            path = (custom or "").strip()
            if path and Path(path).is_file():
                return path
            if path:
                log.warning("模型文件不存在(%s)，改用默认 %s", path, default)
            return str(models_dir / default)

        gpt = weight(self.cfg.tts_gpt_path, "s1v3.ckpt")
        sovits = weight(self.cfg.tts_sovits_path, "s2Gv2ProPlus.pth")
        missing = [name for name in REQUIRED_MODEL_DIRS if not (models_dir / name).is_dir()]
        missing += [p for p in (gpt, sovits) if not Path(p).is_file()]
        if missing:
            raise RuntimeError(
                f"语音模型不完整（模型目录: {models_dir}），缺少: {', '.join(missing)}"
            )
        return str(models_dir), gpt, sovits

    def _ensure_engine(self):
        with self._lock:
            with self._gen_lock:
                gen, voice = self._gen, self._voice
            if self._tts is not None and self._engine_gen == gen:
                return self._tts, voice

            self.status_changed.emit("正在加载语音模型…")
            models_dir, gpt, sovits = self._check_models()
            voice = voice or self._resolve_voice()
            if not voice:
                raise RuntimeError("没有可用的音色：请到 设置→音色管理 配置参考音频")
            tts = _desktop_tts(models_dir, self.cfg.tts_use_bert)
            spk, prompt, text = voice
            tts.load_sovits_model(sovits)
            tts.cache_spk_audio(*spk)
            if text:
                tts.cache_prompt_audio(prompt_audio_paths=prompt, prompt_audio_texts=text, prompt_language="auto")

            # 构建失败时保留旧代际以便重试。构建期间如有变更，下次朗读会再次重建。
            self._tts = tts
            self._gpt_key, self._sovits_key = gpt, sovits
            self._engine_gen = gen
            with self._gen_lock:
                current = self._gen == gen
                if current:
                    self._voice = voice
            if current:
                self.status_changed.emit("语音模型就绪")
            return tts, voice

    def speak(self, text: str) -> bool:
        text = (text or "").strip()
        if not text:
            return False
        with self._lock:  # 串行化合成：热键朗读与结果窗朗读不会同时推理
            try:
                tts, (spk, prompt, ptext) = self._ensure_engine()
                audio = tts.infer(
                    spk_audio_path=spk,
                    prompt_audio_path=prompt,
                    prompt_audio_text=ptext,
                    text=text,
                    text_language=self.cfg.tts_language,
                    prompt_language="auto",
                    gpt_model=self._gpt_key,
                    sovits_model=self._sovits_key,
                )
                audio.play()  # 只入队，播放由 gsv_tts 的后台线程顺序完成
                return True
            except Exception as e:
                log.exception("语音合成失败")
                self.status_changed.emit(f"语音错误: {e}")
                return False
