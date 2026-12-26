"""两种 RapidOCR 接口的离线兼容测试，不加载模型。"""
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
import sys
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch


_spec = spec_from_file_location("ocr_tool", Path(__file__).resolve().parents[3] / "packages" / "ocr" / "ocr.py")
ocr = module_from_spec(_spec)
_spec.loader.exec_module(ocr)


class OCRCompatibilityTests(TestCase):
    def test_legacy_device_and_score(self):
        legacy = SimpleNamespace(RapidOCR=Mock())
        with patch.dict(sys.modules, rapidocr_onnxruntime=legacy), patch.object(sys, "version_info", (3, 12)):
            ocr.build_engine(True)
        legacy.RapidOCR.assert_called_once_with(
            det_use_cuda=True, cls_use_cuda=True, rec_use_cuda=True, text_score=0.0,
        )

    def test_modern_device_and_offline_models(self):
        modern = SimpleNamespace(RapidOCR=Mock(), __file__=__file__)
        with patch.dict(sys.modules, rapidocr=modern, onnxruntime=Mock()), \
             patch.object(sys, "version_info", (3, 13)), patch.object(Path, "is_file") as exists:
            exists.return_value = False
            with self.assertRaises(FileNotFoundError):
                ocr.build_engine(False)
            modern.RapidOCR.assert_not_called()
            exists.return_value = True
            for enabled in (True, False):
                ocr.build_engine(enabled)
                params = modern.RapidOCR.call_args.kwargs["params"]
                self.assertIs(params["EngineConfig.onnxruntime.use_cuda"], enabled)
                self.assertEqual(params["Global.text_score"], 0.0)
                for stage in ("Det", "Cls", "Rec"):
                    self.assertEqual(Path(params[f"{stage}.model_path"]).suffix, ".onnx")

    def test_score_threshold_and_text_match(self):
        legacy = ([[[], " abc ", "0.5"], [[], "xyz", 0.49]], None)
        modern = SimpleNamespace(txts=(" abc ", "xyz"), scores=(0.5, 0.49))
        for result in (legacy, modern):
            self.assertEqual(ocr.recognize_image(Mock(return_value=result), "image", 0.5),
                             ([(0.5, "abc")], None))

    def test_blank_image_and_invalid_input(self):
        for result in ((None, None), SimpleNamespace(txts=None, scores=None)):
            self.assertEqual(ocr.recognize_image(Mock(return_value=result), "blank", 0.5), ([], None))
        lines, error = ocr.recognize_image(Mock(side_effect=ValueError("invalid")), "broken", 0.5)
        self.assertEqual(lines, [])
        self.assertIn("invalid", error)
