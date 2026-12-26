"""启动器测试。模拟外部解释器与 CUDA，既不启动界面也不加载模型。"""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import MagicMock, patch

import launcher
from config import AppConfig


class LauncherTests(TestCase):
    def test_source_checkout_includes_backend_and_ocr(self):
        from config import DEFAULT_ENLIBERY_DIR
        from services.ocr_service import OCR_TOOL_PATH

        self.assertEqual(Path(DEFAULT_ENLIBERY_DIR), launcher.BACKEND)
        self.assertTrue((launcher.BACKEND / "app" / "main.py").is_file())
        self.assertTrue((launcher.BACKEND / "app" / "models" / "translator.py").is_file())
        self.assertEqual(OCR_TOOL_PATH, launcher.OCR)
        self.assertTrue(OCR_TOOL_PATH.is_file())

    def test_local_server_key_respects_explicit_environment(self):
        from services.server_manager import ServerManager

        cfg = SimpleNamespace(server_url="http://127.0.0.1:8000", api_key="ui-example",
                              enlibery_dir=launcher.BACKEND, enlibery_python=sys.executable)
        with (patch.dict(os.environ), patch("subprocess.Popen") as spawn,
              patch("services.server_manager._kill_on_close_job", return_value=None),
              patch.object(Path, "open"), patch.object(Path, "mkdir")):
            os.environ.pop("LIBRARY_API_KEY", None)
            self.assertTrue(ServerManager(cfg)._spawn())
            self.assertEqual(spawn.call_args.kwargs["env"]["LIBRARY_API_KEY"], cfg.api_key)
            self.assertNotIn("LIBRARY_API_KEY", os.environ)
            os.environ["LIBRARY_API_KEY"] = "env-example"
            self.assertTrue(ServerManager(cfg)._spawn())
            self.assertEqual(spawn.call_args.kwargs["env"]["LIBRARY_API_KEY"], "env-example")

    def test_pythonw_and_custom_names(self):
        self.assertEqual(launcher.console_python("bin/PythonW.exe"), Path("bin/python.exe"))
        self.assertEqual(launcher.console_python("bin/custom.exe"), Path("bin/custom.exe"))

    def test_settings_follow_current_python_and_keep_custom_paths(self):
        cfg = AppConfig.__new__(AppConfig)
        cfg._qs = MagicMock()
        with patch("config.DEFAULT_ENLIBERY_PY", "current/python.exe"), \
             patch("config._LEGACY_DESKTOP_PY", Path("old/python.exe")), \
             patch.object(Path, "is_file", return_value=False):
            for saved in (None, "", "old/python.exe"):
                cfg._qs.value.return_value = saved
                self.assertEqual(cfg.enlibery_python, "current/python.exe")
            cfg._qs.value.return_value = "custom/python.exe"
            self.assertEqual(cfg.enlibery_python, "custom/python.exe")
            cfg._qs.setValue.assert_not_called()

    def test_candidate_order_and_deduplication(self):
        env = {"ETRA_PYTHON": "chosen/python.exe", "VIRTUAL_ENV": "venv", "CONDA_PREFIX": "env"}
        with patch.dict(os.environ, env, clear=True), patch.object(sys, "executable", "bin/pythonw.exe"), \
             patch("launcher.registered_pythons", return_value=[Path("bin/python.exe")]):
            self.assertEqual(list(launcher.candidates()), [Path(p).absolute() for p in (
                "chosen/python.exe", "bin/python.exe", "venv/Scripts/python.exe", "env/python.exe")])

    def test_explicit_project_python_skips_probes(self):
        with patch.dict(os.environ, {"ETRA_PYTHON": str(launcher.LOCAL)}), \
             patch.object(Path, "is_file", return_value=True), patch("subprocess.run") as probe:
            self.assertEqual(launcher.select_python(), launcher.LOCAL)
            probe.assert_not_called()

    def test_path_or_current_directory_cannot_override_project(self):
        with patch.dict(os.environ, {"PATH": str(Path.cwd())}, clear=True), \
             patch.object(sys, "executable", str(launcher.LOCAL)), \
             patch("launcher.registered_pythons", return_value=[]), \
             patch.object(Path, "is_file", return_value=True), patch("subprocess.run") as probe:
            self.assertEqual(launcher.select_python(), launcher.LOCAL)
            probe.assert_not_called()

    def test_usable_external_without_project_env(self):
        python = Path("external runtime/python.exe")
        success = subprocess.CompletedProcess([], 0, "ETRA_RUNTIME_OK\n", "")
        with patch("launcher.candidates", return_value=[python]), patch.object(Path, "is_file", return_value=False), \
             patch("subprocess.run", return_value=success) as probe:
            self.assertEqual(launcher.select_python(), python)
            args = probe.call_args.args[0]
            self.assertEqual(args[0], str(python))
            self.assertIn("-E", args)
            self.assertIn("--probe", args)

    def test_failed_and_timed_out_probes_fall_back(self):
        failures = [FileNotFoundError(), subprocess.TimeoutExpired("probe", 30),
                    subprocess.CompletedProcess([], 1, "", "missing"),
                    subprocess.CompletedProcess([], 0, "", "")]
        with patch("launcher.candidates", return_value=[Path(str(i)) for i in range(len(failures))]), \
             patch.object(Path, "is_file", return_value=True), patch("subprocess.run", side_effect=failures) as probe:
            self.assertEqual(launcher.select_python(), launcher.LOCAL)
            self.assertEqual(probe.call_count, len(failures))

    def test_no_usable_interpreter(self):
        with patch("launcher.candidates", return_value=[]), patch.object(Path, "is_file", return_value=False), \
             self.assertRaisesRegex(RuntimeError, "ETRA_PYTHON"):
            launcher.select_python()

    def test_python_and_dependency_versions(self):
        with patch.object(sys, "version_info", (3, 11)), self.assertRaisesRegex(RuntimeError, "3.12"):
            launcher.check_requirements()
        with patch("importlib.util.find_spec", return_value=None), self.assertRaisesRegex(RuntimeError, "PySide6"):
            launcher.check_requirements()
        dist = SimpleNamespace(version="2.10.0", metadata={})
        with patch("importlib.metadata.distribution", return_value=dist):
            with self.assertRaisesRegex(RuntimeError, "torch"):
                launcher.check_requirements()
            dist.version = "2.11.0+cu128"
            dist.metadata["Requires-Python"] = "<3.12"
            with self.assertRaisesRegex(RuntimeError, "Python"):
                launcher.check_requirements()

    def test_only_active_requirement_markers_are_checked(self):
        lines = 'inactive; python_version < "3.12"\nactive; python_version >= "3.12"'
        dist = SimpleNamespace(version="2.11.0+cu128", metadata={})
        with patch.object(Path, "read_text", return_value=lines), \
             patch("importlib.metadata.distribution", return_value=dist) as lookup:
            launcher.check_requirements()
            names = [call.args[0] for call in lookup.call_args_list]
            self.assertIn("active", names)
            self.assertNotIn("inactive", names)

    def test_pythonw_reuses_verified_console_environment_until_changed(self):
        python = Path("runtime/python.exe").absolute()
        success = subprocess.CompletedProcess([], 0, "ETRA_RUNTIME_OK\n", "")
        with tempfile.TemporaryDirectory() as temp, patch("launcher.CACHE", Path(temp) / "runtime"), \
             patch.object(sys, "executable", str(python)), patch("launcher.candidates", return_value=[python]), \
             patch("subprocess.run", return_value=success) as probe:
            self.assertEqual(launcher.select_python(verbose=True), python)
            sys.executable = str(python.with_name("pythonw.exe"))
            self.assertEqual(launcher.select_python(), python)
            self.assertEqual(probe.call_count, 1)
            with patch.dict(os.environ, {"CUDA_VISIBLE_DEVICES": "changed"}):
                self.assertEqual(launcher.select_python(), python)
            self.assertEqual(probe.call_count, 2)
            self.assertEqual(launcher.select_python(verbose=True), python)
            self.assertEqual(probe.call_count, 3)

    def test_failed_recheck_invalidates_cached_result(self):
        python = launcher.console_python(sys.executable)
        with tempfile.TemporaryDirectory() as temp, patch("launcher.CACHE", Path(temp) / "runtime"), \
             patch("launcher.candidates", return_value=[python]), patch("sys.stderr"), \
             patch.object(Path, "is_file", return_value=True), \
             patch("subprocess.run", return_value=subprocess.CompletedProcess([], 1, "", "failed")) as probe:
            launcher.CACHE.write_text(launcher.runtime_stamp(), encoding="ascii")
            self.assertEqual(launcher.select_python(verbose=True), launcher.LOCAL)
            self.assertEqual(launcher.select_python(), launcher.LOCAL)
            self.assertEqual(probe.call_count, 2)

    def test_stamp_tracks_dependencies_and_project_code(self):
        with tempfile.TemporaryDirectory() as temp:
            site = Path(temp) / "site-packages"
            site.mkdir()
            with patch.object(sys, "path", [str(site)]), patch("launcher.OCR", Path(temp) / "ocr.py"):
                original = launcher.runtime_stamp()
                (site / "torch/lib").mkdir(parents=True)
                changed = launcher.runtime_stamp()
                self.assertNotEqual(changed, original)
                launcher.OCR.write_text("pass", encoding="ascii")
                self.assertNotEqual(launcher.runtime_stamp(), changed)

    def test_gpu_and_cpu_runtime(self):
        torch = MagicMock()
        ct2 = MagicMock()
        loader = MagicMock(return_value=ct2)
        ocr = MagicMock()
        modules = {"torch": torch}
        scripts = {str(launcher.BACKEND / "app/config.py"): {"DEVICE": "auto", "load_ctranslate2": loader},
                   str(launcher.OCR): {"load_rapidocr": ocr}}
        with patch.dict(sys.modules), patch("runpy.run_path", side_effect=scripts.__getitem__), \
             patch.object(Path, "is_file", return_value=False) as driver, \
             patch("importlib.import_module", side_effect=modules.get):
            sys.modules.pop("torch", None)
            sys.modules.pop("transformers", None)
            sys.modules["ctranslate2.converters"] = MagicMock()
            sys.modules.pop("ctranslate2.specs", None)
            with self.assertRaisesRegex(RuntimeError, "按需导入"):
                launcher.check_runtime()
            sys.modules.pop("ctranslate2.converters")
            launcher.check_runtime()
            loader.assert_called_with()
            ocr.assert_called_once_with()
            torch.cuda.is_available.assert_not_called()
            driver.return_value = True
            for version in (None, "12.6", "13.0"):
                torch.version.cuda = version
                with self.assertRaisesRegex(RuntimeError, "CUDA 12.8"):
                    launcher.check_runtime()
            torch.version.cuda = "12.8"
            torch.cuda.is_available.return_value = False
            with self.assertRaisesRegex(RuntimeError, "CUDA"):
                launcher.check_runtime()
            torch.cuda.is_available.return_value = True
            ct2.get_cuda_device_count.return_value = 0
            with self.assertRaisesRegex(RuntimeError, "CUDA"):
                launcher.check_runtime()
            ct2.get_cuda_device_count.return_value = 1
            torch.ones.return_value.__matmul__.return_value.item.return_value = 2
            launcher.check_runtime()
            torch.ones.assert_called_with(2, device="cuda")

    def test_check_does_not_start_gui(self):
        with patch.object(sys, "argv", ["launcher.py", "--check"]), \
             patch("launcher.select_python", return_value=launcher.LOCAL), \
             patch("subprocess.Popen") as spawn, patch("builtins.print") as output:
            launcher.launch()
            spawn.assert_not_called()
            output.assert_called_once_with(launcher.LOCAL)

    def test_external_starts_exact_probed_interpreter(self):
        chosen = Path("some env/custom.exe").absolute()
        with patch.object(sys, "argv", ["launcher.py"]), \
             patch("launcher.select_python", return_value=chosen), patch("subprocess.Popen") as spawn:
            launcher.launch()
            spawn.assert_called_once_with([str(chosen), "-E", "main.py"], cwd=launcher.ROOT,
                                          creationflags=subprocess.CREATE_NO_WINDOW)

    def test_local_runs_main_in_process(self):
        main = MagicMock()
        with patch.object(sys, "argv", ["launcher.py"]), patch.dict(sys.modules, {"main": main}), \
             patch("launcher.select_python", return_value=launcher.console_python(sys.executable)), \
             patch("subprocess.Popen") as spawn:
            launcher.launch()
            spawn.assert_not_called()
            main.main.assert_called_once_with()
            self.assertEqual(sys.argv[0], str(launcher.ROOT / "main.py"))
