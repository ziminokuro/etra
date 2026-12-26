import json
import logging
import re
import threading
from dataclasses import dataclass, field
from itertools import batched
from pathlib import Path

from .. import config
from ._device import pick_device

logger = logging.getLogger("library.translator")

_SENT_SPLIT = re.compile(r"(?<=[.!?。！？])\s+|\n+")
MAX_SEQ = 460  # Marian 上下文上限 512 减安全余量
MAX_BATCH = 16


class _MarianTokenizer:
    """本项目 opus-mt 的共享词表。直接用 SentencePiece，跳过 AutoTokenizer 的模型发现。"""

    _special = re.compile(r"(</s>|<unk>|<pad>)")

    def __init__(self, model_dir: Path):
        import sentencepiece

        # Windows 的 SentencePiece 文件接口可能无法打开中文路径。
        self._sp = sentencepiece.SentencePieceProcessor(model_proto=(model_dir / "source.spm").read_bytes())
        self._vocab = set(json.loads((model_dir / "vocab.json").read_text(encoding="utf-8")))

    def encode(self, text: str) -> list[str]:
        # Marian 将语言标记和特殊 token 原样传递。词表 ID 与 SentencePiece ID 不同。
        pieces = []
        for part in self._special.split(text):
            if self._special.fullmatch(part):
                pieces.append(part)
                continue
            if part.startswith(">>") and (end := part.find("<<")) != -1:
                pieces.append(part[:end + 2])
                part = part[end + 2:]
            pieces.extend(self._sp.encode(part, out_type=str))
        return [p if p in self._vocab else "<unk>" for p in pieces] + ["</s>"]

    def decode(self, tokens: list[str]) -> str:
        # 与 MarianTokenizer 的共享词表模式一致，解码也使用 source.spm。
        pieces = [p for p in tokens if not self._special.fullmatch(p)]
        return self._sp.decode_pieces(pieces).replace("▁", " ").strip()


class _TokAdapter:
    """统一 transformers 与直接 tokenizers 库的接口"""

    def __init__(self, tok, kind):
        self._tok = tok
        self._kind = kind

    def encode(self, text) -> list[str]:
        if self._kind == "transformers":
            ids = self._tok.encode(text, add_special_tokens=True)
            return self._tok.convert_ids_to_tokens(ids)
        return self._tok.encode(text).tokens

    def decode(self, toks):
        if self._kind == "transformers":
            ids = list(self._tok.convert_tokens_to_ids(toks))
            return self._tok.decode(ids, skip_special_tokens=True)
        ids = [self._tok.token_to_id(t) for t in toks]
        ids = [i for i in ids if i is not None]
        return self._tok.decode(ids, skip_special_tokens=True)


@dataclass
class Translator:
    model_dir: str = str(config.OPUS_MODEL_DIR)
    device: str = config.DEVICE
    beam: int = 4
    max_seq_len: int = MAX_SEQ

    _worker: object | None = field(default=None, init=False, repr=False)
    _tok: _MarianTokenizer | _TokAdapter | None = field(default=None, init=False, repr=False)
    _lock: threading.Lock = field(default_factory=threading.Lock, init=False, repr=False)
    _device_name: str = ""

    def is_ready(self) -> bool:
        return (Path(self.model_dir) / "model.bin").exists()

    def load(self):
        if self._worker is not None:
            return
        with self._lock:
            if self._worker is not None:
                return
            if not self.is_ready():
                raise config.MissingResource(
                    "缺少本地翻译模型，请在 services/backend 下运行 "
                    "python scripts/download_models.py --only opus"
                )
            # 延迟加载推理库，健康检查和词典查询无需初始化 CTranslate2。
            ctranslate2 = config.load_ctranslate2()

            tokenizer = _load_tokenizer(self.model_dir)
            device = pick_device(self.device)
            logger.info("loading %s on %s (int8)", Path(self.model_dir).name, device)
            try:
                worker = ctranslate2.Translator(
                    str(self.model_dir), device=device, compute_type="int8"
                )
            except Exception as e:
                if device == "cpu":
                    raise
                logger.warning("translator load on %s failed (%s); falling back to cpu", device, e)
                worker = ctranslate2.Translator(
                    str(self.model_dir), device="cpu", compute_type="int8"
                )
                device = "cpu"
            self._tok = tokenizer
            self._device_name = device
            self._worker = worker  # 最后发布就绪标记，避免并发请求拿到半初始化的模型
            logger.info("translator ready on %s", device)

    def _chunks(self, text: str, sources: dict[str, list[str]] | None = None) -> list[str]:
        """保留短文上下文，超长才按句子、词边界切块。复用测长得到的 token。"""
        if not text or not text.strip():
            return []
        if sources is None:
            sources = {}
        if text in sources:
            return [text]
        tokens = self._tok.encode(text)
        if len(tokens) <= self.max_seq_len:
            sources[text] = tokens
            return [text]
        if len(text) < 2:
            raise ValueError("max_seq_len too small to encode a single character")
        parts = _SENT_SPLIT.split(text)
        if len(parts) == 1:
            parts = _split_at_word(text, len(text) // 2)
        return [chunk for part in parts for chunk in self._chunks(part, sources)]

    def translate(self, text: str) -> str:
        return self.translate_many([text])[0]

    def translate_many(self, texts: list[str]) -> list[str]:
        """按请求去重并分批推理，按原序还原全文或音频分段。每批之间释放推理锁。"""
        if not any(t and t.strip() for t in texts):
            return [""] * len(texts)
        self.load()
        sources = {}
        groups = [self._chunks(text, sources) for text in texts]
        outputs = {}
        for batch in batched(sources, MAX_BATCH):
            results = self._translate_batch([sources[part] for part in batch])
            for part, result in zip(batch, results, strict=True):
                outputs[part] = self._tok.decode(result.hypotheses[0]).strip()
        return [" ".join(outputs[p] for p in parts if outputs[p]) for parts in groups]

    def _translate_batch(self, sources: list[list[str]]):
        with self._lock:
            try:
                return self._worker.translate_batch(sources, beam_size=self.beam)
            except RuntimeError as e:
                if self._device_name == "cpu" or not any(lib in str(e).lower() for lib in ("cublas", "cudnn")):
                    raise
                ctranslate2 = config.load_ctranslate2()

                logger.warning("GPU inference failed (%s); switching translator to cpu", e)
                self._worker = ctranslate2.Translator(
                    str(self.model_dir), device="cpu", compute_type="int8"
                )
                self._device_name = "cpu"
                return self._worker.translate_batch(sources, beam_size=self.beam)


def _split_at_word(s: str, cut: int) -> tuple[str, str]:
    """在 cut 附近按词边界把 s 切成两段（第二段可能为空）。

    优先取 cut 之前最后一个空格，其次取 cut 之后第一个空格；整段没有空格才硬切。
    在词中间硬切会把一个单词劈成两半分别送译，两边都得到乱码。"""
    cut = min(max(cut, 1), len(s) - 1)
    sep = s.rfind(" ", 0, cut)
    if sep <= 0:
        sep = s.find(" ", cut)
    if sep > 0:
        return s[:sep], s[sep + 1:]
    return s[:cut], s[cut:]


def _load_tokenizer(model_dir):
    model_dir = Path(model_dir)
    settings = model_dir / "tokenizer_config.json"
    if settings.is_file():
        cfg = json.loads(settings.read_text(encoding="utf-8"))
        if (cfg.get("tokenizer_class") == "MarianTokenizer" and not cfg.get("separate_vocabs")
                and not cfg.get("sp_model_kwargs") and cfg.get("target_lang") == "zho"):
            try:
                return _MarianTokenizer(model_dir)
            except (ImportError, OSError, RuntimeError) as e:
                logger.warning("SentencePiece unavailable (%s); trying tokenizer adapters", e)
    try:
        import transformers

        logging.getLogger("transformers.tokenization_utils_base").setLevel(logging.ERROR)
        tok = transformers.AutoTokenizer.from_pretrained(
            str(model_dir), local_files_only=True, trust_remote_code=False
        )
        if not callable(getattr(tok, "encode", None)):
            raise ValueError("分词器未正确初始化")
        return _TokAdapter(tok, "transformers")
    except Exception as e:
        if not (model_dir / "tokenizer.json").is_file():
            raise RuntimeError(f"无法加载 {model_dir} 的分词器，请检查模型文件和 sentencepiece 安装") from e
        logger.warning("transformers tokenizer load failed (%s); falling back to tokenizers", e)
    from tokenizers import Tokenizer

    return _TokAdapter(Tokenizer.from_file(str(model_dir / "tokenizer.json")), "tokenizers")
