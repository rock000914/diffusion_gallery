import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
_TEMP = tempfile.TemporaryDirectory(prefix="dg_parameter_wheel_tests_")
for key in ("LOCALAPPDATA", "APPDATA"):
    os.environ[key] = str(Path(_TEMP.name) / key)
os.environ["PNG_VIEWER_DEFAULT_FOLDER"] = _TEMP.name

from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
from PySide6.QtGui import QWheelEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import (
    QApplication, QComboBox, QDialog, QDoubleSpinBox, QGraphicsView, QLabel,
    QScrollArea, QSlider, QSpinBox, QVBoxLayout, QWidget,
)
from PIL import Image
import png_viewer as pv

_PARAMETER_TYPES = (QSpinBox, QDoubleSpinBox, QSlider, QComboBox)


def wheel_event(target, delta=QPoint(0, 120)):
    position = QPointF(target.rect().center())
    return QWheelEvent(
        position, QPointF(target.mapToGlobal(position.toPoint())),
        QPoint(), delta, Qt.MouseButton.NoButton,
        Qt.KeyboardModifier.NoModifier, Qt.ScrollPhase.NoScrollPhase, False,
    )


class _WheelView(QGraphicsView):
    def __init__(self):
        super().__init__()
        self.wheel_count = 0

    def wheelEvent(self, event):
        self.wheel_count += 1
        event.accept()


class ParameterWheelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.filter = pv._ParameterWheelFilter(cls.app)
        cls.app.installEventFilter(cls.filter)

    @classmethod
    def tearDownClass(cls):
        cls.app.removeEventFilter(cls.filter)

    def make_control(self, kind):
        if kind == "spin":
            return QSpinBox(), "value"
        if kind == "double":
            return QDoubleSpinBox(), "value"
        if kind == "slider":
            return QSlider(Qt.Orientation.Horizontal), "value"
        combo = QComboBox()
        combo.addItems(["first", "second", "third"])
        return combo, "currentIndex"

    def test_all_parameter_types_keep_values_and_scroll_parent(self):
        for kind in ("spin", "double", "slider", "combo"):
            with self.subTest(kind=kind):
                content = QWidget()
                content.resize(600, 1200)
                layout = QVBoxLayout(content)
                layout.addWidget(QLabel("spacer"))
                control, attribute = self.make_control(kind)
                layout.addWidget(control)
                scroll = QScrollArea()
                scroll.setWidget(content)
                scroll.resize(300, 200)
                scroll.show()
                self.app.processEvents()
                before = getattr(control, attribute)()
                bar = scroll.verticalScrollBar()
                self.assertGreater(bar.maximum(), 0)
                bar.setValue(bar.maximum() // 2)
                previous_scroll = bar.value()

                QApplication.sendEvent(control, wheel_event(control))
                self.app.processEvents()

                self.assertEqual(getattr(control, attribute)(), before)
                self.assertLess(bar.value(), previous_scroll)

                horizontal = scroll.horizontalScrollBar()
                horizontal.setValue(horizontal.maximum() // 2)
                previous_horizontal = horizontal.value()
                QApplication.sendEvent(control, wheel_event(control, QPoint(120, 0)))
                self.app.processEvents()
                self.assertEqual(getattr(control, attribute)(), before)
                self.assertLess(horizontal.value(), previous_horizontal)
                control.deleteLater()
                scroll.deleteLater()
                self.app.processEvents()

    def test_wheel_without_scroll_parent_is_ignored(self):
        for kind in ("spin", "double", "slider", "combo"):
            with self.subTest(kind=kind):
                control, attribute = self.make_control(kind)
                control.show()
                self.app.processEvents()
                before = getattr(control, attribute)()
                QApplication.sendEvent(control, wheel_event(control))
                self.app.processEvents()
                self.assertEqual(getattr(control, attribute)(), before)
                control.deleteLater()
                self.app.processEvents()

    def test_keyboard_operation_is_unchanged(self):
        spin = QSpinBox()
        spin.setValue(3)
        QTest.keyClick(spin, Qt.Key.Key_Up)
        self.assertEqual(spin.value(), 4)

        double = QDoubleSpinBox()
        double.setDecimals(2)
        double.setSingleStep(0.1)
        double.setValue(1.5)
        QTest.keyClick(double, Qt.Key.Key_Up)
        self.assertAlmostEqual(double.value(), 1.6)

        slider = QSlider(Qt.Orientation.Horizontal)
        slider.setValue(3)
        QTest.keyClick(slider, Qt.Key.Key_Right)
        self.assertEqual(slider.value(), 4)

        combo = QComboBox()
        combo.addItems(["first", "second"])
        QTest.keyClick(combo, Qt.Key.Key_Down)
        self.assertEqual(combo.currentIndex(), 1)

    def test_combo_popup_view_remains_scrollable(self):
        combo = QComboBox()
        combo.addItems([str(index) for index in range(50)])
        combo.show()
        combo.showPopup()
        self.app.processEvents()
        view = combo.view()
        event = wheel_event(view)
        self.assertFalse(self.filter.eventFilter(view, event))
        view.verticalScrollBar().setValue(5)
        self.app.processEvents()
        self.assertGreater(view.verticalScrollBar().value(), 0)
        self.assertEqual(combo.currentIndex(), 0)
        combo.hidePopup()
        combo.deleteLater()
        self.app.processEvents()

    def test_graphics_view_wheel_zoom_is_not_filtered(self):
        view = _WheelView()
        view.show()
        self.app.processEvents()
        QApplication.sendEvent(view.viewport(), wheel_event(view.viewport()))
        self.app.processEvents()
        self.assertEqual(view.wheel_count, 1)
        view.deleteLater()
        self.app.processEvents()

    def test_non_wheel_events_pass_through(self):
        control = QSpinBox()
        press = QEvent(QEvent.Type.MouseButtonPress)
        self.assertFalse(self.filter.eventFilter(control, press))

    def test_real_application_screens_keep_all_parameter_values(self):
        image_path = Path(_TEMP.name) / "wheel_screen.png"
        Image.new("RGB", (320, 240), (40, 90, 150)).save(image_path)
        inventory = {}

        def exercise(screen, root):
            counts = {kind.__name__: 0 for kind in _PARAMETER_TYPES}
            controls = [control for kind in _PARAMETER_TYPES
                        for control in root.findChildren(kind)]
            for control in controls:
                attribute = "currentIndex" if isinstance(control, QComboBox) else "value"
                before = getattr(control, attribute)()
                QApplication.sendEvent(control, wheel_event(control))
                self.app.processEvents()
                self.assertEqual(getattr(control, attribute)(), before,
                                 f"{screen}: {type(control).__name__}")
                counts[type(control).__name__] += 1
            inventory[screen] = counts
            self.assertGreater(sum(counts.values()), 0, screen)

        win = pv.MainWindow(initial_path=_TEMP.name)
        win.resize(1400, 900)
        win.show()
        self.app.processEvents()
        viewer = None
        settings = None
        popup = None
        advanced = None
        captured_dialogs = []
        try:
            exercise("MainWindow", win)
            settings = pv.SettingsDialog(win, win._cfg, win._enabled_exts, win._loop_mode)
            settings.show()
            self.app.processEvents()
            exercise("SettingsDialog", settings)

            viewer = pv.FullViewer(win, str(image_path), [str(image_path)],
                                   slideshow=False, fit_mode="fit")
            viewer.resize(1400, 900)
            viewer.show()
            self.app.processEvents()
            exercise("FullViewer", viewer)
            viewer._open_volume_popup()
            popup = viewer._vol_popup
            self.app.processEvents()
            exercise("HmvVolumeEffectPopup", popup)

            win._build_adv_search_popup()
            advanced = win._adv_popup
            advanced.show()
            self.app.processEvents()
            exercise("DetailedSearchPopup", advanced)

            def capture_exec(dialog):
                captured_dialogs.append(dialog)
                return QDialog.DialogCode.Rejected

            with patch.object(pv.QDialog, "exec", capture_exec):
                # [v2.43.51] V41 #3: pane-width dialog abolished; the
                # spins now live in SettingsDialog (exercised above).
                win._overlay_adjust(str(image_path))
                exercise("LogoAdjustDialog", captured_dialogs[-1])
        finally:
            if advanced is not None:
                advanced.close()
            if popup is not None:
                popup.close()
            if settings is not None:
                settings.reject()
            for dialog in captured_dialogs:
                dialog.reject()
                dialog.deleteLater()
            if viewer is not None:
                viewer.close()
            win.close()
            self.app.processEvents()

        self.assertEqual({kind for counts in inventory.values()
                          for kind, count in counts.items() if count},
                         {kind.__name__ for kind in _PARAMETER_TYPES})
        print("PARAMETER_WHEEL_REAL_SCREENS", inventory)


if __name__ == "__main__":
    unittest.main()
