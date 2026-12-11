import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
ISOLATED = tempfile.TemporaryDirectory(prefix="dg_reopen_15_")
for key in ("LOCALAPPDATA", "APPDATA"):
    os.environ[key] = str(Path(ISOLATED.name) / key)
os.environ["PNG_VIEWER_DEFAULT_FOLDER"] = ISOLATED.name
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.argv = ["png_viewer.py"]
sys.path.insert(0, str(ROOT))

from PySide6.QtWidgets import QApplication, QMainWindow
import png_viewer as pv


class ViewerReopen15Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication(sys.argv)

    def setUp(self):
        self.main = MainWindowHarness()
        self.paths = ["a.png", "b.png"]

    def tearDown(self):
        self.main.close()
        self.app.processEvents()

    def test_visible_viewer_is_reused_raised_and_moves_to_clicked_image(self):
        viewer = Mock()
        viewer.isVisible.return_value = True
        viewer.isMinimized.return_value = False
        viewer._paths = self.paths
        self.main._full_viewer = viewer
        with patch.object(pv, "FullViewer") as factory:
            self.main._open_full("b.png")
            factory.assert_not_called()
        viewer.raise_.assert_called_once_with()
        viewer.activateWindow.assert_called_once_with()
        self.assertEqual(viewer._idx, 1)
        viewer._show_image.assert_called_once_with()

    def test_minimized_viewer_is_restored(self):
        viewer = Mock()
        viewer.isVisible.return_value = True
        viewer.isMinimized.return_value = True
        viewer._paths = self.paths
        self.main._full_viewer = viewer
        self.main._open_full("a.png")
        viewer.showNormal.assert_called_once_with()

    def test_hidden_viewer_is_replaced(self):
        old = Mock()
        old.isVisible.return_value = False
        new = Mock()
        self.main._full_viewer = old
        with patch.object(pv, "FullViewer", return_value=new) as factory:
            self.main._open_full("b.png")
            factory.assert_called_once()
        old.deleteLater.assert_called_once_with()
        self.assertIs(self.main._full_viewer, new)

    def test_stale_destroyed_signal_does_not_clear_replacement(self):
        old = Mock()
        old.isVisible.return_value = False
        new = Mock()
        self.main._full_viewer = old
        with patch.object(pv, "FullViewer", return_value=new):
            self.main._open_full("b.png")
        handler = new.destroyed.connect.call_args.args[0]
        replacement = Mock()
        self.main._full_viewer = replacement
        handler()
        self.assertIs(self.main._full_viewer, replacement)

    def test_destroyed_signal_clears_matching_viewer(self):
        viewer = Mock()
        with patch.object(pv, "FullViewer", return_value=viewer), \
                patch.object(pv, "save_cfg"):
            self.main._open_full("a.png")
        handler = viewer.destroyed.connect.call_args.args[0]
        handler()
        self.assertIsNone(self.main._full_viewer)

    def test_repeated_open_close_cycles(self):
        for index in range(10):
            viewer = Mock()
            with patch.object(pv, "FullViewer", return_value=viewer), \
                    patch.object(pv, "save_cfg"):
                self.main._open_full(self.paths[index % 2])
            viewer.finished.connect.call_args.args[0]()
            self.assertIsNone(self.main._full_viewer)


class MainWindowHarness(QMainWindow):
    def __init__(self):
        super().__init__()
        self._full_viewer = None
        self._filter_worker = None
        self._cfg = {"fullviewer_maximized": False, "fullviewer_fit_mode": "fit"}
        self._loop_mode = "loop"
        self._grid_source_paths = ["a.png", "b.png"]
        self._all_paths = self._grid_source_paths
        self._click_prefetch = None
        self._perf = Mock()

    _open_full = pv.MainWindow._open_full


if __name__ == "__main__":
    unittest.main()
