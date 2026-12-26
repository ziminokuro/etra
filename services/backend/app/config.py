import os
import sys
from importlib import import_module
from pathlib import Path
from threading import Lock
from types import ModuleType

ROOT = Path(__file__).resolve().parent.parent
DEVICE = os.environ.get("LIBRARY_DEVICE", "auto")


class MissingResource(RuntimeError):
    """A required local dictionary or model has not been prepared."""


_NVIDIA_DLL_DIRS = {}  # 持有 add_dll_directory 返回的句柄，防止被 GC 回收
_CUDA_DLLS = (
    "cublas64_12.dll", "cublasLt64_12.dll", "cudart64_12.dll",
    "cudnn64_9.dll", "cudnn_ops64_9.dll", "cudnn_cnn64_9.dll", "cudnn_graph64_9.dll",
)


def _cuda_dll_dirs(override: str | None) -> list[Path]:
    """优先使用当前环境的 CUDA 库，查找时无需导入 torch。"""
    if override is not None:
        # 允许显式指定多个目录。设为空串时完全交给系统加载器。
        return [Path(p).absolute() for p in override.split(os.pathsep) if p and Path(p).is_dir()]
    import sysconfig

    site = Path(sysconfig.get_path("purelib"))
    desktop = ROOT.parents[1] / "apps" / "desktop" / ".venv" / "Lib" / "site-packages"
    for packages in dict.fromkeys((site, desktop)):
        lib = packages / "torch" / "lib"
        if all((lib / name).is_file() for name in _CUDA_DLLS):
            return [lib]

    # 独立部署也支持 requirements-gpu.txt 提供的运行库。
    base = site / "nvidia"
    dirs = [base / lib / "bin" for lib in ("cublas", "cuda_runtime", "cudnn", "cuda_nvrtc")]
    return [d for d in dirs if d.is_dir()]


def _add_nvidia_dll_dirs():
    if os.name != "nt" or DEVICE == "cpu":
        return
    override = os.environ.get("LIBRARY_CUDA_DLL_DIR")
    dirs = list(dict.fromkeys(_cuda_dll_dirs(override)))
    if not dirs:
        return
    for directory in dirs:
        if directory not in _NVIDIA_DLL_DIRS:
            try:
                _NVIDIA_DLL_DIRS[directory] = os.add_dll_directory(str(directory))
            except OSError:
                pass  # CTranslate2 还会通过 PATH 查找动态库

    # 自动发现的目录排在已有 PATH 之后，只有显式指定时才优先使用。
    paths = os.environ.get("PATH", "").split(os.pathsep)
    if override:
        paths = [str(d) for d in dirs] + [p for p in paths if Path(p) not in dirs]
    else:
        seen = {Path(p) for p in paths}
        paths.extend(str(d) for d in dirs if d not in seen)
    os.environ["PATH"] = os.pathsep.join(p for p in paths if p)


_add_nvidia_dll_dirs()


_ct2_lock = Lock()
_CONVERSION_PACKAGES = ("converters", "specs")


def _ct2_attribute(name):
    if name in _CONVERSION_PACKAGES:
        return import_module(f"ctranslate2.{name}")
    raise AttributeError(name)


def load_ctranslate2():
    """保留 CT2 4.8.1 原生初始化，仅把转换相关包改为首次访问时加载。"""
    with _ct2_lock:
        if "ctranslate2" in sys.modules:
            return import_module("ctranslate2")
        # CT2 的 __init__ 会主动导入这两个包。只在导入期间占位，不能将
        # LazyLoader 留在 sys.modules，否则 torch 枚举模块时会触发循环导入。
        pending = {}
        try:
            for name in _CONVERSION_PACKAGES:
                key = f"ctranslate2.{name}"
                if key not in sys.modules:
                    pending[name] = sys.modules[key] = ModuleType(key)
            module = import_module("ctranslate2")
        finally:
            for stub in pending.values():
                if sys.modules.get(stub.__name__) is stub:
                    del sys.modules[stub.__name__]
        for name, stub in pending.items():
            if vars(module).get(name) is stub:
                delattr(module, name)
        vars(module).setdefault("__getattr__", _ct2_attribute)
        return module


DATA_DIR = Path(os.environ.get("LIBRARY_DATA_DIR", ROOT / "data"))
MODELS_DIR = Path(os.environ.get("LIBRARY_MODELS_DIR", ROOT / "models"))

ECDICT_DB = Path(os.environ.get("LIBRARY_ECDICT_DB", DATA_DIR / "ecdict.db"))
WHISPER_MODEL_DIR = Path(os.environ.get("LIBRARY_WHISPER_DIR", MODELS_DIR / "faster-whisper-small"))
WHISPER_MODEL_NAME = os.environ.get("LIBRARY_WHISPER_MODEL", "small")
OPUS_MODEL_DIR = Path(os.environ.get("LIBRARY_OPUS_DIR", MODELS_DIR / "opus-mt-en-zh-ct2"))

API_KEY = os.environ.get("LIBRARY_API_KEY", "dev-key-change-me")
CACHE_LIMIT = int(os.environ.get("LIBRARY_CACHE_LIMIT", "4096"))
