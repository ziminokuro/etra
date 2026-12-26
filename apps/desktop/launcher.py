"""Windows 无控制台入口。--check 强制复验所选外部解释器，不打开桌面。"""
import os
from pathlib import Path
import subprocess
import sys


ROOT = Path(__file__).resolve().parent
WORKSPACE = ROOT.parents[1]
LOCAL = ROOT / ".venv" / "Scripts" / "python.exe"
BACKEND = WORKSPACE / "services" / "backend"
OCR = WORKSPACE / "packages" / "ocr" / "ocr.py"
CACHE = ROOT / "logs" / "runtime-check.sha256"


def console_python(executable):
    path = Path(executable)
    return path.with_name("python.exe") if path.name.lower() == "pythonw.exe" else path


def registered_pythons():
    """仅从 Windows 中已注册的安装目录自动发现，不执行当前目录或 PATH 中的程序。"""
    import winreg

    user = Path(os.environ.get("APPDATA", "")) / "Python"
    for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        try:
            with winreg.OpenKey(hive, r"Software\Python\PythonCore") as key:
                versions = [winreg.EnumKey(key, i) for i in range(winreg.QueryInfoKey(key)[0])]
                for version in sorted(versions, reverse=True):
                    try:
                        folder = Path(winreg.QueryValue(key, version + r"\InstallPath"))
                    except OSError:
                        continue
                    # 跳过没有 Qt 的普通安装，不额外启动解释器。
                    user_site = user / ("Python" + version.replace(".", "")) / "site-packages"
                    if folder.is_absolute() and ((folder / "Lib/site-packages/PySide6").is_dir()
                                                 or (user_site / "PySide6").is_dir()):
                        yield folder / "python.exe"
        except OSError:
            continue


def candidates():
    """不解析虚拟环境的符号链接，避免丢失解释器所属环境。"""
    override = os.getenv("ETRA_PYTHON")
    if override and console_python(override).absolute() == LOCAL and LOCAL.is_file():
        yield LOCAL
        return
    paths = [override, sys.executable]
    if os.getenv("VIRTUAL_ENV"):
        paths.append(Path(os.environ["VIRTUAL_ENV"]) / "Scripts" / "python.exe")
    if os.getenv("CONDA_PREFIX"):
        paths.append(Path(os.environ["CONDA_PREFIX"]) / "python.exe")
    paths.extend(registered_pythons())
    seen = {LOCAL}
    for item in paths:
        if item:
            path = console_python(item).absolute()
            if path not in seen and path.parent.name.lower() != "windowsapps":
                seen.add(path)
                yield path


def check_requirements():
    """只在候选解释器内检查依赖。先筛掉缺 GUI 依赖的普通系统 Python。"""
    from importlib.util import find_spec

    if sys.version_info < (3, 12) or sys.maxsize <= 2**32:
        raise RuntimeError("需要 64 位 Python 3.12 或更高版本")
    if find_spec("PySide6") is None:
        raise RuntimeError("缺少 PySide6")

    from importlib.metadata import distribution
    from packaging.requirements import Requirement
    from packaging.specifiers import SpecifierSet

    requirements = ["torch==2.11.0", "torchaudio==2.11.0"]
    for folder in (ROOT, BACKEND):
        requirements.extend((folder / "requirements.txt").read_text(encoding="utf-8").splitlines())
    for line in requirements:
        line = line.partition("#")[0].strip()
        if not line:
            continue
        req = Requirement(line)
        if req.marker and not req.marker.evaluate():
            continue
        dist = distribution(req.name)
        if dist.version not in req.specifier:
            raise RuntimeError(f"{req.name} {dist.version} 不满足 {req.specifier}")
        supported = dist.metadata.get("Requires-Python")
        if supported and sys.version.split()[0] not in SpecifierSet(supported):
            raise RuntimeError(f"{req.name} 要求 Python {supported}")


def check_runtime():
    """仅在隔离的候选进程中加载原生扩展。不能让 CPU 包替代在用的 GPU 环境。"""
    from importlib import import_module
    from runpy import run_path

    # 只影响探测子进程，按后端的实际顺序注册 CUDA DLL 目录。
    backend = run_path(str(BACKEND / "app" / "config.py"))
    ct2 = backend["load_ctranslate2"]()
    import_module("faster_whisper")
    if {"torch", "transformers", "ctranslate2.converters", "ctranslate2.specs"}.intersection(sys.modules):
        raise RuntimeError("后端未启用 CTranslate2 按需导入")
    run_path(str(OCR))["load_rapidocr"]()
    for module in ("PySide6.QtWidgets", "sentencepiece", "torchaudio", "gsv_tts"):
        import_module(module)
    driver = Path(os.environ.get("SystemRoot", "C:/Windows")) / "System32" / "nvcuda.dll"
    if driver.is_file() or backend["DEVICE"] == "cuda":
        torch = import_module("torch")
        cuda = tuple(map(int, (torch.version.cuda or "0").split(".")))
        if not (12, 8) <= cuda < (13,):
            raise RuntimeError("本项目需要 CUDA 12.8 或更高的 12.x 版本")
        if not torch.cuda.is_available() or not ct2.get_cuda_device_count():
            raise RuntimeError("CUDA 不可用")
        if (torch.ones(2, device="cuda") @ torch.ones(2, device="cuda")).item() != 2:
            raise RuntimeError("CUDA 运算异常")


def runtime_stamp():
    """只记录当前环境的变更标志。缓存中不存储或读取可执行路径。"""
    from hashlib import sha256

    watched = [console_python(sys.executable), Path(__file__), ROOT / "requirements.txt",
               BACKEND / "requirements.txt", BACKEND / "app/config.py", OCR,
               Path(os.environ.get("SystemRoot", "C:/Windows")) / "System32/nvcuda.dll"]
    for site in map(Path, sys.path):
        if site.name.lower() == "site-packages":
            # pip 安装、移除或升级包会改变 site-packages 的目录时间。
            watched.extend((site, site / "torch/lib", site / "torch/version.py",
                            site / "ctranslate2/__init__.py", site / "PySide6/QtWidgets.pyd"))
    values = [sys.version, os.getenv("LIBRARY_DEVICE"), os.getenv("LIBRARY_CUDA_DLL_DIR"),
              os.getenv("CUDA_VISIBLE_DEVICES")]
    for path in watched:
        try:
            info = path.stat()
            values.append((str(path), info.st_mtime_ns, info.st_size))
        except OSError:
            values.append((str(path), None))
    return sha256(repr(values).encode()).hexdigest()


def select_python(verbose=False):
    for path in candidates():
        if path == LOCAL:
            return path
        # pythonw 和同目录 python 共享一次成功探测。其他解释器须在各自进程中验证。
        current = path == console_python(sys.executable)
        if current:
            try:
                if not verbose and CACHE.read_bytes() == runtime_stamp().encode("ascii"):
                    return path
            except OSError:
                pass
        try:
            result = subprocess.run(
                [str(path), "-E", "-B", "-X", "utf8", __file__, "--probe"],
                cwd=ROOT, capture_output=True, encoding="utf-8", errors="replace",
                creationflags=subprocess.CREATE_NO_WINDOW, timeout=90,
            )
            if result.returncode == 0 and result.stdout.rstrip().endswith("ETRA_RUNTIME_OK"):
                if current:
                    try:
                        CACHE.parent.mkdir(exist_ok=True)
                        CACHE.write_bytes(runtime_stamp().encode("ascii"))
                    except OSError:
                        pass  # 只读部署仍可启动
                return path
            reason = result.stderr.strip() or f"退出码 {result.returncode}"
        except (OSError, subprocess.TimeoutExpired) as exc:
            reason = str(exc)
        if current and verbose:
            try:
                CACHE.unlink(missing_ok=True)
            except OSError:
                pass
        if verbose:
            print(f"{path}: {reason}", file=sys.stderr)
    # 项目本身已通过完整回归，不重复导入重型库。
    if LOCAL.is_file():
        return LOCAL
    raise RuntimeError("找不到兼容的 Python。请检查 ETRA_PYTHON 或恢复项目 .venv。")


def launch():
    if "--probe" in sys.argv:
        check_requirements()
        check_runtime()
        print("ETRA_RUNTIME_OK")
        return
    check_only = "--check" in sys.argv
    python = select_python(verbose=check_only)
    if check_only:
        print(python)
    elif python == console_python(sys.executable):
        from main import main
        sys.argv[0] = str(ROOT / "main.py")
        main()
    else:
        # 直接使用探测过的可执行文件，避免同目录的其他 Python 与其 ABI 不符。
        subprocess.Popen([str(python), "-E", "main.py"],
                         cwd=ROOT, creationflags=subprocess.CREATE_NO_WINDOW)


if __name__ == "__main__":
    try:
        launch()
    except Exception as error:
        if sys.stderr is None:
            import ctypes
            ctypes.windll.user32.MessageBoxW(None, str(error), "etra", 16)
        else:
            print(error, file=sys.stderr)
        sys.exit(1)
