import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication
from hmv.contracts import ProgressUpdate
from hmv.initialization_widget import InitializationWidget


class InitializationWidgetTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_progress_displays_only_reported_values(self):
        widget = InitializationWidget()
        widget.show_progress(ProgressUpdate("audio", 2, 4, "2/4"), 0.25)
        self.assertEqual(widget._progress.value(), 25)
        self.assertEqual(widget._progress.format(), "25%")
        self.assertEqual(widget._detail_label.text(), "2/4")
        self.assertFalse(widget._error_label.isVisible())
        widget.close()

    def test_error_names_stage_and_message(self):
        widget = InitializationWidget()
        widget.show_error("analysis", "音声解析失敗")
        self.assertEqual(widget._stage_label.text(), "analysis")
        self.assertEqual(widget._error_label.text(), "音声解析失敗")
        self.assertFalse(widget._error_label.isHidden())
        widget.reset()
        self.assertEqual(widget._progress.value(), 0)
        self.assertFalse(widget._error_label.isVisible())
        widget.close()


if __name__ == "__main__":
    unittest.main()
