import argparse
import os
import sqlite3
import urllib.request
import zipfile
from contextlib import closing
from importlib.util import find_spec
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
MODELS = ROOT / "models"

os.environ.setdefault("HF_HUB_ENABLE_HF_TRANSFER", "0")

ECDICT_ZIP = "https://github.com/skywind3000/ECDICT/releases/download/1.0.28/ecdict-sqlite-28.zip"
ECDICT_ZIP_PATH = DATA / "ecdict-sqlite-28.zip"
ECDICT_DB = DATA / "ecdict.db"
WHISPER_REPO = "Systran/faster-whisper-small"
WHISPER_DIR = MODELS / "faster-whisper-small"
OPUS_REPO = "Helsinki-NLP/opus-mt-en-zh"
OPUS_RAW = MODELS / "opus-mt-en-zh-raw"
OPUS_CT2 = MODELS / "opus-mt-en-zh-ct2"


def log(msg):
    print(f"[download] {msg}", flush=True)


def download_file(url, dest: Path, desc: str):
    if dest.exists() and dest.stat().st_size > 1000:
        log(f"skip {desc} (already at {dest})")
        return
    log(f"downloading {desc} -> {dest}  ({url})")
    tmp = dest.with_suffix(dest.suffix + ".part")
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=60) as r, open(tmp, "wb") as f:
        total = int(r.headers.get("Content-Length", 0))
        done = 0
        while True:
            chunk = r.read(1 << 20)
            if not chunk:
                break
            f.write(chunk)
            done += len(chunk)
            if total:
                pct = done * 100 // total
                print(f"\r  {desc}: {done // (1 << 20)} MB / {total // (1 << 20)} MB ({pct}%)", end="", flush=True)
    print()
    if total and done != total:
        raise OSError(f"{desc} 下载不完整，请重新运行下载命令")
    tmp.replace(dest)


def compact_ecdict(path: Path):
    """只处理新解压的词典。确认唯一约束覆盖相同列、顺序和排序规则后再移除重复索引。"""
    with closing(sqlite3.connect(path)) as db:
        indexes = db.execute("PRAGMA index_list(stardict)").fetchall()
        if not indexes:
            raise ValueError("词典缺少 stardict 索引")

        def keys(name):
            return tuple(db.execute(
                "SELECT cid, [desc], coll FROM pragma_index_xinfo(?) WHERE [key] ORDER BY seqno", (name,)
            ))

        unique = {keys(name) for _, name, _, origin, partial in indexes if origin == "u" and not partial}
        redundant = {"stardict_1", "stardict_2", "sd_1"}
        removed = False
        for _, name, _, origin, partial in indexes:
            if name in redundant and origin == "c" and not partial and keys(name) in unique:
                db.execute(f'DROP INDEX "{name}"')
                removed = True
        if removed:
            db.execute("VACUUM")
        if db.execute("PRAGMA quick_check").fetchone() != ("ok",):
            raise ValueError("词典完整性检查失败")


def setup_ecdict():
    DATA.mkdir(parents=True, exist_ok=True)
    if ECDICT_DB.is_file():
        print("[download] ECDICT db already present, skip")
        return
    downloaded = not ECDICT_ZIP_PATH.exists()
    download_file(ECDICT_ZIP, ECDICT_ZIP_PATH, "ecdict-sqlite-28.zip")
    log("extracting zip")
    with TemporaryDirectory(dir=DATA) as tmp, zipfile.ZipFile(ECDICT_ZIP_PATH) as z:
        names = z.namelist()
        db_name = next(n for n in names if n.lower().endswith((".db", ".sqlite")))
        extracted = Path(z.extract(db_name, tmp))
        compact_ecdict(extracted)
        extracted.replace(ECDICT_DB)
    if downloaded:
        ECDICT_ZIP_PATH.unlink()
    log(f"ECDICT ready: {ECDICT_DB} ({ECDICT_DB.stat().st_size >> 20} MB)")


def hf_download(repo, dest):
    if repo == WHISPER_REPO:
        required = ("config.json", "model.bin", "tokenizer.json")
    else:
        required = ("config.json", "source.spm", "target.spm", "vocab.json")
        if not (dest / "model.safetensors").is_file():
            required += ("pytorch_model.bin",)
    if all((dest / name).is_file() for name in required):
        print(f"[download] {repo} already present, skip")
        return False
    from huggingface_hub import snapshot_download
    log(f"hf download {repo} -> {dest}")
    snapshot_download(repo_id=repo, local_dir=str(dest), ignore_patterns=["*.h5", "*.msgpack", "*.ot"])
    return True


def setup_whisper():
    hf_download(WHISPER_REPO, WHISPER_DIR)


def ensure_conversion_deps():
    # 下载脚本不修改当前环境。模型已就绪时无需引入 PyTorch。
    if not all(find_spec(name) for name in ("torch", "transformers", "sentencepiece", "ctranslate2")):
        raise RuntimeError("缺少可选转换依赖，请先执行 python -m pip install -r requirements-convert.txt")


def _wrap_numpy_variables(spec):
    """CT2 4.8.1 序列化只接受 Variable。量化后的 NumPy 裸标量也要参与包装。"""
    import numpy as np
    from ctranslate2.specs.model_spec import NumpyVariable, visit_spec

    def wrap(layer, name, value):
        if isinstance(value, (np.generic, np.ndarray)):
            setattr(layer, name.rsplit("/", 1)[-1], NumpyVariable(np.asarray(value)))

    visit_spec(spec, wrap)


def convert_opus(raw: Path, output: Path):
    # 明确选择 Marian，避免 TransformersConverter 使用不适用的 AutoTokenizer。
    from transformers import AutoConfig, MarianMTModel, MarianTokenizer
    from ctranslate2.converters.transformers import _MODEL_LOADERS

    cfg = AutoConfig.from_pretrained(raw, local_files_only=True)
    model = MarianMTModel.from_pretrained(raw, config=cfg, local_files_only=True)
    tok = MarianTokenizer.from_pretrained(raw, local_files_only=True)
    spec = _MODEL_LOADERS[type(cfg).__name__](model, tok)
    spec.validate()
    spec.optimize(quantization="int8")
    _wrap_numpy_variables(spec)
    output.mkdir(parents=True, exist_ok=True)
    spec.save(str(output))
    tok.save_pretrained(output)


def setup_opus():
    if (OPUS_CT2 / "model.bin").is_file():
        print("[download] opus-mt-ct2 already present, skip")
        return
    ensure_conversion_deps()
    hf_download(OPUS_REPO, OPUS_RAW)
    log("converting opus-mt-en-zh to CTranslate2 (int8) ...")
    # 先转换到临时目录，最后发布 model.bin，防止中断后误判为已完成。
    OPUS_CT2.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=OPUS_CT2.parent) as tmp:
        staging = Path(tmp)
        convert_opus(OPUS_RAW, staging)
        for item in staging.iterdir():
            if item.name != "model.bin":
                item.replace(OPUS_CT2 / item.name)
        (staging / "model.bin").replace(OPUS_CT2 / "model.bin")
    log(f"opus-mt-ct2 ready: {OPUS_CT2}")


def main(argv=None):
    tasks = {"ecdict": setup_ecdict, "whisper": setup_whisper, "opus": setup_opus}
    parser = argparse.ArgumentParser(description="准备 etra 离线资源")
    parser.add_argument("--only", nargs="+", choices=tuple(tasks), help="只准备指定资源，默认全部准备")
    args = parser.parse_args(argv)
    for name in dict.fromkeys(args.only or tasks):
        tasks[name]()
    log("done")


if __name__ == "__main__":
    main()
