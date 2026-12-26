"""OCR 服务：复用工作区 packages/ocr/ocr.py 的识别逻辑（rapidocr-onnxruntime）。

图片在内存中直接送入识别（QImage → numpy），不产生临时文件。
"""
import importlib.util
import threading
from functools import cache

from PySide6.QtGui import QImage

from launcher import OCR as OCR_TOOL_PATH


@cache
def _load_ocr_module():
    spec = importlib.util.spec_from_file_location("ocr_tool", OCR_TOOL_PATH)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def qimage_to_bgr(img: QImage):
    """QImage → (H, W, 3) uint8 BGR，与 cv2.imread 的输出一致（RapidOCR 的模型按此输入训练）。

    让 Qt 一次完成通道转换。按实际行跨度跳过填充，拷贝后不依赖 QImage 的生命周期。
    """
    import numpy as np  # 首次识别时才在工作线程加载

    if img.isNull():
        raise RuntimeError("识别失败: 图片为空")
    bgr = img.convertToFormat(QImage.Format.Format_BGR888)
    return np.ndarray(
        (bgr.height(), bgr.width(), 3), dtype=np.uint8, buffer=bgr.constBits(),
        strides=(bgr.bytesPerLine(), 3, 1),
    ).copy()


class OCRService:
    def __init__(self, min_score: float = 0.5, use_cuda: bool = False):
        self._config_lock = threading.Lock()
        self.reconfigure(min_score, use_cuda)
        self._engine = None
        self._engine_cuda = None
        self._lock = threading.Lock()  # 引擎创建与识别串行化

    def reconfigure(self, min_score: float, use_cuda: bool):
        # 设置窗口只更新配置。引擎的创建、释放都留到工作线程。
        with self._config_lock:
            self.min_score = min_score
            self.use_cuda = use_cuda

    def _ensure_engine(self, use_cuda: bool | None = None):
        if use_cuda is None:
            use_cuda = self.use_cuda
        if self._engine is None or self._engine_cuda != use_cuda:
            self._engine = _load_ocr_module().build_engine(use_cuda)
            self._engine_cuda = use_cuda
        return self._engine

    def prepare(self):
        """在工作线程预备当前设备，和实际识别共用锁及引擎。"""
        with self._lock:
            with self._config_lock:
                use_cuda = self.use_cuda
            self._ensure_engine(use_cuda)

    def ocr_file(self, path: str) -> list[str]:
        """识别图片文件，返回英文行列表（默认剥离非英文字符）。"""
        return self._run(path)

    def ocr_image(self, image: QImage) -> list[str]:
        """识别内存中的图片（剪贴板图片 / 截图），不落盘。"""
        return self._run(qimage_to_bgr(image))

    def _run(self, source) -> list[str]:
        with self._lock:
            with self._config_lock:
                min_score, use_cuda = self.min_score, self.use_cuda
            engine = self._ensure_engine(use_cuda)
            mod = _load_ocr_module()
            lines, error = mod.recognize_image(engine, source, min_score)
        if error:
            raise RuntimeError(error)
        return mod.format_output(lines, keep_mixed=False)
