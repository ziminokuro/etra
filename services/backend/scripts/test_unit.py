"""etra 后端单元测试。可在 services/backend 目录下运行 python scripts/test_unit.py。"""
import atexit
import io
import json
import os
import random
import sqlite3
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

from app import config  # noqa: E402
from app.dict_lookup import DictLookup  # noqa: E402
from app.models._device import pick_device  # noqa: E402
from app.models.translator import MAX_BATCH, Translator, _load_tokenizer  # noqa: E402
from app.router import Engine, _LRUCache, engine  # noqa: E402

TESTS = []


def check(name):
    def deco(fn):
        TESTS.append((name, fn))
        return fn

    return deco


def _sample_lookup(**kwargs):
    """优先使用本地词典。未下载时在内存建表，仍然走真实 SQL 和缓存。"""
    lookup = DictLookup(**kwargs)
    if lookup.is_ready():
        return lookup
    db = sqlite3.connect(":memory:", check_same_thread=False)
    atexit.register(db.close)
    db.execute("""CREATE TABLE stardict(
        word TEXT UNIQUE COLLATE NOCASE, phonetic, translation, pos, collins,
        oxford, tag, bnc, frq, exchange, detail)""")
    words = ["light", "hello", "world", "aardvark", "xylophone", "pneumonoultra", "translucent", "QQQ", "zzz"]
    db.executemany("INSERT INTO stardict (word, phonetic, translation) VALUES (?, ?, ?)",
                   [(word, "laɪt" if word == "light" else "", "示例") for word in words])
    lookup._conn = db
    return lookup


def hammer(threads, fn):
    """多线程跑 fn，任何线程抛异常都会让测试失败。"""
    errors = []

    def run(n):
        try:
            for _ in range(3000):
                fn(n)
        except Exception as e:  # noqa: BLE001
            errors.append(repr(e))

    ts = [threading.Thread(target=run, args=(i,)) for i in range(threads)]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    assert not errors, f"并发异常: {errors[:3]}"


@check("冷启动：健康检查、模型状态和词典不导入推理库")
def _():
    # 应在首次 pick_device('auto') 之前执行。
    from app.main import health, models_status

    assert health()["status"] == "ok"
    assert not models_status()["translator"]["loaded"]
    with patch.object(engine, "lookup", _sample_lookup()):
        assert engine.translate("light")["mode"] == "dict"
    loaded = {"torch", "ctranslate2", "transformers", "faster_whisper"}.intersection(sys.modules)
    assert not loaded, loaded


@check("无资源启动：HTTP 提示缺失项，缺词典时自动模式仍能使用翻译模型")
def _():
    from fastapi.testclient import TestClient

    from app.main import app

    with TemporaryDirectory() as tmp, TestClient(app, headers={"X-API-Key": config.API_KEY}) as client:
        stub = Engine()
        stub.lookup = DictLookup(db_path=str(Path(tmp) / "missing.db"))
        stub.translator.model_dir = stub.asr.model_dir = tmp
        with patch("app.main.engine", stub):
            for resource, response in (
                ("ecdict", client.get("/api/dict", params={"word": "light"})),
                ("ecdict", client.post("/api/translate", json={"text": "light", "mode": "dict"})),
                ("opus", client.post("/api/translate", json={"text": "light"})),
                ("whisper", client.post("/api/transcribe", files={"file": ("test.wav", b"audio")})),
            ):
                assert response.status_code == 503, response.text
                assert f"--only {resource}" in response.json()["detail"]
            assert not list(Path(tmp).iterdir())
            stub.translator.translate = Mock(return_value="光")
            response = client.post("/api/translate", json={"text": "light"})
            assert response.status_code == 200 and response.json()["mode"] == "model"


@check("准备安卓词典：--only ecdict 不下载语音和翻译模型")
def _():
    from scripts import download_models as setup

    with (patch.object(setup, "setup_ecdict") as ecdict, patch.object(setup, "setup_opus") as opus,
          patch.object(setup, "setup_whisper") as whisper):
        setup.main(["--only", "ecdict"])
        ecdict.assert_called_once_with()
        opus.assert_not_called()
        whisper.assert_not_called()


@check("推理库：首次导入失败时恢复 Python 导入路径")
def _():
    original = {k for k in sys.modules if k.startswith("ctranslate2")}
    with patch.object(config, "import_module", side_effect=ImportError("CT2 unavailable")):
        try:
            config.load_ctranslate2()
        except ImportError:
            pass
        else:
            raise AssertionError("应保留原始导入错误")
    assert {k for k in sys.modules if k.startswith("ctranslate2")} == original


@check("推理库：并发首次导入只初始化一次，不加载模型转换依赖")
def _():
    with ThreadPoolExecutor(max_workers=4) as pool:
        modules = list(pool.map(lambda _: config.load_ctranslate2(), range(8)))
    ctranslate2 = modules[0]
    assert all(m is ctranslate2 for m in modules)
    from faster_whisper import WhisperModel

    assert ctranslate2.Translator and ctranslate2.models.Whisper and WhisperModel
    loaded = {"torch", "transformers", "ctranslate2.converters", "ctranslate2.specs"}.intersection(sys.modules)
    assert not loaded, f"意外加载 {loaded}"
    assert {"converters", "specs"}.isdisjoint(vars(ctranslate2))


@check("资源准备：缺少转换依赖时不修改系统 Python")
def _():
    from scripts import download_models as setup

    with patch.object(setup, "find_spec", return_value=None), patch("subprocess.run") as run:
        try:
            setup.ensure_conversion_deps()
        except RuntimeError as exc:
            assert "requirements-convert.txt" in str(exc)
        else:
            raise AssertionError("缺少转换依赖应给出提示")
        run.assert_not_called()


@check("资源准备：转换后包装 NumPy 标量，保留已包装变量和别名")
def _():
    import numpy as np
    from scripts import download_models as setup

    marker = object()
    layer = SimpleNamespace(scale=np.float32(0.25), weight=marker, alias="encoder/weight")

    def visit(spec, fn):
        for name, value in vars(spec).items():
            fn(spec, f"encoder/{name}", value)

    # 后端单测无需安装转换依赖，也不应因此导入 PyTorch。
    api = SimpleNamespace(visit_spec=visit, NumpyVariable=Mock())
    with patch.dict(sys.modules, {"ctranslate2.specs.model_spec": api}):
        setup._wrap_numpy_variables(layer)
    api.NumpyVariable.assert_called_once()
    scalar = api.NumpyVariable.call_args.args[0]
    assert isinstance(scalar, np.ndarray) and scalar.shape == () and scalar.dtype == np.float32
    assert scalar.item() == 0.25 and layer.scale is api.NumpyVariable.return_value
    assert layer.weight is marker and layer.alias == "encoder/weight"


@check("资源准备：只清理本次下载且已成功解压的词典包，现有模型跳过转换")
def _():
    import sqlite3
    from contextlib import closing
    from zipfile import ZipFile

    from scripts import download_models as setup

    def make_archive(_url, dest, _desc):
        with ZipFile(dest, "w") as archive:
            archive.write(source, "stardict.db")

    with TemporaryDirectory() as tmp:
        data = Path(tmp)
        source = data / "source.db"
        with closing(sqlite3.connect(source)) as conn:
            conn.executescript("""
                CREATE TABLE stardict (id INTEGER PRIMARY KEY UNIQUE, word TEXT UNIQUE COLLATE NOCASE);
                CREATE UNIQUE INDEX stardict_1 ON stardict(id);
                CREATE UNIQUE INDEX stardict_2 ON stardict(word);
                CREATE INDEX sd_1 ON stardict(word COLLATE BINARY);
                INSERT INTO stardict VALUES(1, 'Hello');
            """)
        db = data / "ecdict.db"
        saved = data / "saved.zip"
        (data / "model.bin").touch()
        with patch.multiple(setup, DATA=data, ECDICT_DB=db, ECDICT_ZIP_PATH=saved, OPUS_CT2=data), \
                patch.object(setup, "ensure_conversion_deps") as install:
            with patch.object(setup, "download_file", side_effect=make_archive):
                setup.setup_ecdict()
            assert not saved.exists()
            with closing(sqlite3.connect(db)) as conn:
                assert conn.execute("SELECT word FROM stardict WHERE word='hello'").fetchone() == ("Hello",)
                indexes = {row[1] for row in conn.execute("PRAGMA index_list(stardict)")}
                assert not indexes.intersection({"stardict_1", "stardict_2"})
                assert "sd_1" in indexes, "同列但排序规则不同的索引必须保留"
            db.unlink()
            make_archive(None, saved, None)
            with patch.object(setup, "download_file"):
                setup.setup_ecdict()
            assert saved.is_file() and db.is_file()
            setup.setup_opus()
            install.assert_not_called()


@check("CUDA 目录：显式指定、桌面共享、独立部署与无库环境")
def _():
    with TemporaryDirectory() as tmp:
        workspace = Path(tmp)
        desktop = workspace / "apps" / "desktop" / ".venv" / "Lib" / "site-packages" / "torch" / "lib"
        desktop.mkdir(parents=True)
        for name in config._CUDA_DLLS:
            (desktop / name).touch()
        site = workspace / "backend-packages"
        standalone = [site / "nvidia" / pkg / "bin" for pkg in ("cublas", "cuda_runtime", "cudnn", "cuda_nvrtc")]
        with patch.object(config, "ROOT", workspace / "services" / "backend"), patch("sysconfig.get_path", return_value=str(site)):
            for directory in standalone:
                directory.mkdir(parents=True)
            custom = os.pathsep.join(map(str, standalone[:2]))
            assert config._cuda_dll_dirs(custom) == standalone[:2]
            assert config._cuda_dll_dirs("") == []
            assert config._cuda_dll_dirs(None) == [desktop]
            local = site / "torch" / "lib"
            local.mkdir(parents=True)
            for name in config._CUDA_DLLS:
                (local / name).touch()
            assert config._cuda_dll_dirs(None) == [local]
            (local / "cublas64_12.dll").unlink()
            assert config._cuda_dll_dirs(None) == [desktop]
            (desktop / "cublasLt64_12.dll").unlink()
            assert config._cuda_dll_dirs(None) == standalone
            for directory in standalone:
                directory.rmdir()
            assert config._cuda_dll_dirs(None) == []


@check("CUDA 注册：保留原 PATH、持有 DLL 句柄、CPU 模式不注入且不修改 Python 搜索路径")
def _():
    if os.name != "nt":
        return "仅 Windows 注册 DLL"
    original = list(sys.path)
    with TemporaryDirectory() as tmp, patch.dict(os.environ, {"PATH": "existing"}), \
            patch.object(config, "_NVIDIA_DLL_DIRS", {}), patch.object(os, "add_dll_directory") as register, \
            patch.object(config, "_cuda_dll_dirs", return_value=[Path(tmp)]) as discover:
        os.environ.pop("LIBRARY_CUDA_DLL_DIR", None)
        with patch.object(config, "DEVICE", "cpu"):
            config._add_nvidia_dll_dirs()
            discover.assert_not_called()
        with patch.object(config, "DEVICE", "auto"):
            config._add_nvidia_dll_dirs()
            config._add_nvidia_dll_dirs()
        register.assert_called_once_with(tmp)
        assert config._NVIDIA_DLL_DIRS[Path(tmp)] is register.return_value
        assert os.environ["PATH"] == "existing" + os.pathsep + tmp
        os.environ["LIBRARY_CUDA_DLL_DIR"] = tmp
        with patch.object(config, "DEVICE", "cuda"):
            config._add_nvidia_dll_dirs()
        assert os.environ["PATH"] == tmp + os.pathsep + "existing"
        assert sys.path == original


@check("设备选择：显式指定优先，auto 落在 cuda/cpu 之内")
def _():
    assert pick_device("cuda") == "cuda" and pick_device("cpu") == "cpu"
    auto = pick_device("auto")
    assert auto in ("cuda", "cpu")
    return f"auto -> {auto}"


@check("转写初始化：VAD 失败时允许重试，GPU 不可用时仍能回退 CPU")
def _():
    from app.models.asr import ASR

    asr = ASR(device="cuda")
    cpu = object()
    with patch.object(asr, "is_ready", return_value=True), \
            patch("faster_whisper.WhisperModel", side_effect=[object(), RuntimeError("cuda"), cpu]) as load, \
            patch("faster_whisper.vad.get_vad_model", side_effect=[RuntimeError("vad"), object()]) as vad:
        try:
            asr.load()
        except RuntimeError as exc:
            assert str(exc) == "vad"
        assert asr._model is None and not asr._device_name
        asr.load()
        asr.load()
        assert asr._model is cpu and asr._device_name == "cpu"
        assert load.call_count == 3 and vad.call_count == 2


@check("翻译缓存 LRU：8 线程并发读写无异常，容量不超上限")
def _():
    c = _LRUCache(50)
    rnd = random.Random(1)

    def op(_n):
        k = f"k{rnd.randrange(200)}"
        if rnd.random() < 0.5:
            c.put(k, {"v": k})
        else:
            c.get(k)

    hammer(8, op)
    assert len(c) <= 50
    c.clear()
    assert len(c) == 0
    return "8 线程 x 3000 次"


@check("词典只读打开：支持特殊路径，禁止写入，不自动创建缺失的词典")
def _():
    with TemporaryDirectory() as tmp:
        path = Path(tmp) / "词典 #100%.db"
        d = DictLookup(db_path=str(path))
        assert not d.is_ready()
        try:
            d.query("light")
        except sqlite3.OperationalError as exc:
            assert exc.sqlite_errorcode == sqlite3.SQLITE_CANTOPEN
        else:
            raise AssertionError("缺少词典时应打开失败")
        assert not path.exists()
        db = sqlite3.connect(path)
        try:
            db.execute("CREATE TABLE stardict (word TEXT COLLATE NOCASE)")
            db.execute("INSERT INTO stardict VALUES ('light')")
            db.commit()
        finally:
            db.close()
        try:
            assert d.suggest("Li") == ["light"]
            try:
                d._connect().execute("INSERT INTO stardict VALUES ('test')")
            except sqlite3.OperationalError as exc:
                assert exc.sqlite_errorcode == sqlite3.SQLITE_READONLY
            else:
                raise AssertionError("词典允许写入")
        finally:
            if d._conn is not None:
                d._conn.close()


@check("词典联想：结果全部以给定前缀开头")
def _():
    d = _sample_lookup()
    for prefix in ("aardvar", "xylophon", "pneumonoultra", "translucen", "QQQ", "zzz"):
        words = d.suggest(prefix, 10)
        bad = [w for w in words if not w.lower().startswith(prefix.lower())]
        assert words and not bad, f"{prefix!r}: {bad}"
    assert d.suggest("qqqqzzzz") == [] and d.suggest("") == []
    return "6 个前缀 + 空结果"


@check("词典查询：大小写无关、命中音标与释义、非法输入返回 None")
def _():
    d = _sample_lookup()
    a, b = d.query("light"), d.query("Light")
    assert a and b and a["word"] == b["word"] and a["phonetic"] and a["translation"]
    with patch.object(d, "_query_db", wraps=d._query_db) as query:
        assert d.query("zzzzqqqqqq") is None
        assert d.query("ZZZZQQQQQQ") is None  # 负缓存再命中也必须返回 None
        query.assert_called_once()
    assert d.query("a b") is None             # 非法词形
    return f"light /{a['phonetic']}/"


@check("词典缓存：小容量下 8 线程并发查询无异常")
def _():
    d = _sample_lookup(cache_size=20)
    pool = [f"word{i}" for i in range(40)] + ["light", "zzzzqqqqqq"]
    seen = {}

    def op(_n):
        w = random.choice(pool)
        r = d.query(w)
        if r is not None and r.get("word") == w:
            seen[w] = r["phonetic"]

    hammer(8, op)
    assert len(seen) <= len(pool)
    return f"{len(seen)} 个词有稳定结果"


@check("自动分派：双词任一未收录只推理一次，缓存按模式隔离")
def _():
    e = Engine()
    e.lookup = _sample_lookup()
    e.translate_cache = _LRUCache(2)
    e.translator.translate = Mock(return_value="译文")
    text = "light zzzzqqqqqq"
    assert e.translate(text) == e.translate(text) == {"mode": "model", "input": text, "output": "译文"}
    e.translator.translate.assert_called_once_with(text)
    e.translate(text, mode="model")
    assert e.translator.translate.call_count == 2
    assert [entry["word"] for entry in e.translate("hello world")["entries"]] == ["hello", "world"]


@check("分词器：缺少 SentencePiece 和 Transformers 时仍可使用 tokenizer.json")
def _():
    from tokenizers import Tokenizer, models

    with TemporaryDirectory() as tmp:
        cfg = {"tokenizer_class": "MarianTokenizer", "target_lang": "zho"}
        (Path(tmp) / "tokenizer_config.json").write_text(json.dumps(cfg), encoding="utf-8")
        toy = Tokenizer(models.WordLevel({"<unk>": 0, "hello": 1}, unk_token="<unk>"))
        toy.save(str(Path(tmp) / "tokenizer.json"))
        with patch.dict(sys.modules, {"sentencepiece": None, "transformers": None}):
            tok = _load_tokenizer(tmp)
            assert tok.decode(tok.encode("hello")) == "hello"


@check("模型初始化：分词器失败后可重试，运行时 cuBLAS 故障回退至 CPU")
def _():
    t = Translator(device="cuda")
    tok = SimpleNamespace(encode=str.split, decode=" ".join)
    gpu, cpu = Mock(), Mock()
    gpu.translate_batch.side_effect = RuntimeError("cuBLAS unavailable")
    cpu.translate_batch.return_value = [SimpleNamespace(hypotheses=[["ok"]])]
    with patch.object(t, "is_ready", return_value=True), \
            patch("app.models.translator._load_tokenizer", side_effect=[RuntimeError("tokenizer"), tok]), \
            patch("ctranslate2.Translator", side_effect=[gpu, cpu]) as load:
        try:
            t.load()
        except RuntimeError as e:
            assert str(e) == "tokenizer"
        assert t._worker is None
        assert t.translate("hello") == "ok" and t._device_name == "cpu"
        assert [call.kwargs["device"] for call in load.call_args_list] == ["cuda", "cpu"]


@check("翻译分块：超长文本按句切块，每块不超模型上限且词序不变")
def _():
    t = Translator()
    t._tok = _load_tokenizer(t.model_dir) if t.is_ready() else SimpleNamespace(encode=str.split)
    text = "The quick brown fox jumps over the lazy dog near the river bank. " * 80
    assert len(t._tok.encode(text)) > t.max_seq_len
    by_sentence = t._chunks(text)
    assert len(by_sentence) > 1
    for c in by_sentence:
        assert 0 < len(t._tok.encode(c)) <= t.max_seq_len
    assert " ".join(by_sentence).split() == text.split()
    return f"{len(by_sentence)} 块, 上限 {t.max_seq_len} token"


@check("翻译分块：没有标点的超长单句按词边界切分，不超上限、不丢词、不劈开单词")
def _():
    t = Translator()
    t._tok = _load_tokenizer(t.model_dir) if t.is_ready() else SimpleNamespace(encode=str.split)
    text = " ".join(f"tok{i}" for i in range(3000))
    chunks = t._chunks(text)
    assert len(chunks) > 1
    for c in chunks:
        assert 0 < len(t._tok.encode(c)) <= t.max_seq_len
    assert " ".join(chunks).split() == text.split()
    return f"{len(chunks)} 块, 3000 词无丢字"


@check("批量翻译：限批、去重并保持空段、重复句与短文上下文")
def _():
    sizes = []

    def infer(sources, beam_size):
        sizes.append(len(sources))
        return [SimpleNamespace(hypotheses=[source]) for source in sources]

    t = Translator(max_seq_len=4)
    t._worker = SimpleNamespace(translate_batch=infer)
    t._tok = SimpleNamespace(encode=str.split, decode=" ".join)
    inputs = [f"item{i}." for i in range(MAX_BATCH + 1)]
    inputs += ["", "item0.", " ".join(inputs)]
    assert t.translate_many(inputs) == inputs
    assert sizes == [MAX_BATCH, 1], sizes
    assert t._chunks("One. Two.") == ["One. Two."]


@check("音频转写：上传流直接交给 ASR，分段与全文一并翻译并按序写回")
def _():
    e = Engine()
    audio = io.BytesIO(b"fake audio")
    e.asr.transcribe = Mock(return_value={
        "segments": [{"text": "a"}, {"text": "b"}], "text": "a b",
    })
    e.translator.translate_many = Mock(return_value=["甲", "乙", "甲乙"])
    result = e.transcribe("sample.wav", audio, quality="fast", translate=True)
    e.asr.transcribe.assert_called_once_with(audio, quality="fast")
    e.translator.translate_many.assert_called_once_with(["a", "b", "a b"])
    assert [s["translation"] for s in result["segments"]] == ["甲", "乙"]
    assert result["translation"] == "甲乙"


@check("切换模型：拒绝 CUDA 回退和非中文输出，失败时保留原引擎")
def _():
    e = Engine()
    original = e.translator
    original._device_name = "cuda"
    with (TemporaryDirectory() as tmp, patch("app.model_check.Translator") as candidate,
          patch("app.model_check.pick_device", return_value="cpu")):
        for name in ("model.bin", "tokenizer.json"):
            (Path(tmp) / name).touch()
        candidate.return_value._device_name = "cpu"
        candidate.return_value.translate.return_value = "中文"
        for device, message in (("cpu", "CUDA"), ("cuda", "中文")):
            if device == "cuda":
                candidate.return_value._device_name = device
                candidate.return_value.translate.return_value = "Only English"
            try:
                e.switch_translation_model(tmp, False)
            except (ValueError, RuntimeError) as exc:
                assert message in str(exc), exc
            else:
                raise AssertionError("不兼容模型不应生效")
            assert e.translator is original


@check("切换模型：保留 ASR 和词典，在途请求不会污染新缓存和渐进会话")
def _():
    e = Engine()
    asr, lookup = e.asr, e.lookup
    started, release = threading.Event(), threading.Event()

    def slow(text):
        started.set()
        assert release.wait(5)
        return "旧结果"

    e.translator.translate = slow
    e._sess_cache["demo"] = {"same": "旧结果"}
    new = SimpleNamespace(translate=lambda _: "新结果")
    with ThreadPoolExecutor(max_workers=1) as pool:
        pending = pool.submit(e.translate, "same", "model")
        try:
            assert started.wait(5)
            with patch("app.model_check.validate_model", return_value=(new, {})):
                e.switch_translation_model("test", False)
            assert e.incremental("same", "demo")["translation"] == "新结果"
            assert e.asr is asr and e.lookup is lookup
        finally:
            release.set()
        assert pending.result()["output"] == "旧结果"
        assert e.translate("same", "model")["output"] == "新结果"


@check("渐进翻译：在途请求不阻塞重置，迟到结果不覆盖新会话")
def _():
    e = Engine()
    started, release = threading.Event(), threading.Event()

    def translate(text):
        started.set()
        assert release.wait(5)
        return "旧译文"

    e.translator.translate = translate
    with ThreadPoolExecutor(max_workers=2) as pool:
        old = pool.submit(e.incremental, "hi")
        try:
            assert started.wait(5)
            assert pool.submit(e.incremental, "", reset=True).result(timeout=2)["reset"]
            e.translator.translate = lambda text: "新译文"
            assert e.incremental("hi")["translation"] == "新译文"
        finally:
            release.set()
        assert old.result()["translation"] == "旧译文"
        assert e.incremental("hi")["translation"] == "新译文"


@check("渐进翻译会话缓存：会话数有上限")
def _():
    original = engine.translator.translate
    engine.translator.translate = lambda s: "T:" + s
    try:
        for i in range(300):
            engine._sess_cache[f"s{i}"] = {"x": "y"}
        engine.incremental("brand new sentence", session_id="fresh")
        assert len(engine._sess_cache) <= 256
        r = engine.incremental("brand new sentence", session_id="fresh")
        assert r["translation"] == "T:brand new sentence"
    finally:
        engine.translator.translate = original
        engine._sess_cache.clear()
    return "300 会话 -> 裁剪到 256 以内"


@check("调试接口：只提供 OpenAPI 描述，鉴权信息与端点一致")
def _():
    from app.main import app

    paths = {route.path for route in app.routes}
    assert "/openapi.json" in paths and paths.isdisjoint({"/docs", "/redoc"})
    schema = app.openapi()
    assert "security" not in schema["paths"]["/api/health"]["get"]
    assert schema["paths"]["/api/translate"]["post"]["security"] == [{"ApiKeyAuth": []}]
    assert schema["components"]["securitySchemes"]["ApiKeyAuth"]["name"] == "X-API-Key"


@check("路由：清缓存仅限 POST，健康检查免鉴权，其余端点都需要 API Key")
def _():
    from fastapi.dependencies.models import Dependant
    from fastapi.routing import APIRoute

    from app.main import app, check_api_key

    routes = {r.path: r for r in app.routes if isinstance(r, APIRoute)}
    assert set(routes["/api/cache/clear"].methods) == {"POST"}
    assert set(routes["/api/health"].methods) == {"GET"}
    for path, r in routes.items():
        needs_key = any(d.call is check_api_key for d in r.dependant.dependencies if isinstance(d, Dependant))
        assert needs_key == (path != "/api/health"), path
    return f"{len(routes)} 个端点"


def test_backend():
    """支持 pytest 及独立脚本运行。"""
    import traceback

    failures = []
    for name, fn in TESTS:
        try:
            detail = fn()
            print(f"[PASS] {name}" + (f"  ({detail})" if detail else ""))
        except Exception:
            failures.append(name)
            print(f"[FAIL] {name}\n{traceback.format_exc()}")
    print(f"\n后端单元测试: {len(TESTS) - len(failures)} 通过 / {len(failures)} 失败")
    assert not failures, failures


if __name__ == "__main__":
    test_backend()
