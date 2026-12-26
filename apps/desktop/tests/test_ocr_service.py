"""在 apps/desktop 下执行 python -m unittest discover -s tests -p test_ocr_service.py。"""
from concurrent.futures import ThreadPoolExecutor
import threading
from unittest import TestCase
from unittest.mock import patch

from PySide6.QtGui import QColor, QImage

from services.ocr_service import OCRService, _load_ocr_module, qimage_to_bgr


class OCRServiceTests(TestCase):
    def test_bgr_copy_ignores_padding_and_outlives_source(self):
        image = QImage(5, 2, QImage.Format.Format_BGR888)
        image.fill(QColor("#123456"))
        image.setPixel(4, 1, 0xFF789ABC)
        pixels = qimage_to_bgr(image)
        image.fill(0)
        self.assertTrue(pixels.flags.c_contiguous and pixels.flags.owndata)
        self.assertEqual(pixels[0, 0].tolist(), [0x56, 0x34, 0x12])
        self.assertEqual(pixels[1, 4].tolist(), [0xBC, 0x9A, 0x78])

    def test_prepare_shares_engine_until_device_changes(self):
        service = OCRService()
        with patch.object(_load_ocr_module(), "build_engine", return_value=lambda _: ([], None)) as build:
            service.prepare()
            service.ocr_file("first.png")
            build.assert_called_once_with(False)
            service.reconfigure(0.4, True)
            service.ocr_file("second.png")
            self.assertEqual(build.call_count, 2)
            build.assert_called_with(True)

    def test_reconfigure_during_engine_load(self):
        service = OCRService()
        loading, resume = threading.Event(), threading.Event()
        devices = []

        def build_engine(*, det_use_cuda, cls_use_cuda, rec_use_cuda, text_score):
            devices.append((det_use_cuda, cls_use_cuda, rec_use_cuda))
            self.assertEqual(text_score, 0.0)
            loading.set()
            self.assertTrue(resume.wait(5), "配置更新被模型加载阻塞")
            return lambda _: ([(None, "中Hello", 0.4)], None)

        with patch.object(_load_ocr_module(), "load_rapidocr", return_value=(build_engine, None)), \
             ThreadPoolExecutor(1) as pool:
            first = pool.submit(service.ocr_file, "a.png")
            self.assertTrue(loading.wait(5))
            service.reconfigure(0.3, True)
            resume.set()
            self.assertEqual(first.result(), [])
            self.assertEqual(service.ocr_file("b.png"), ["Hello"])
            service.reconfigure(0.9, True)
            self.assertEqual(service.ocr_file("c.png"), [])
            self.assertEqual(devices, [(False, False, False), (True, True, True)])
