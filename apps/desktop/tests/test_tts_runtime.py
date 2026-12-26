"""桌面 TTS 只调整自身的缓存与清理行为。"""
import sys
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from services.tts_service import _desktop_tts


class DesktopTTSTests(TestCase):
    def test_inference_cleanup_is_local(self):
        class BaseTTS:
            def __init__(self, **options):
                self.options = options
                self.tts_config = SimpleNamespace(device=SimpleNamespace(type="cuda"))

            def _empty_cache(self):
                return "original"

        torch = Mock()
        with patch.dict(sys.modules, torch=torch, gsv_tts=SimpleNamespace(TTS=BaseTTS)), \
             patch("gc.collect") as collect:
            engine = _desktop_tts("models", True)
            self.assertTrue(engine.options["use_bert"])
            self.assertEqual(engine.options["gpt_cache"], [(1, 512), (1, 768), (1, 1024)])
            engine._empty_cache()
            collect.assert_called_once_with(0)
            torch.cuda.empty_cache.assert_called_once_with()
            self.assertEqual(BaseTTS()._empty_cache(), "original")
            engine.tts_config.device.type = "cpu"
            self.assertEqual(engine._empty_cache(), "original")
            self.assertEqual(collect.call_count, 1)
