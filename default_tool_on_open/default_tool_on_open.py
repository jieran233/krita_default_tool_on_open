"""Default Tool On Open - a Krita plugin.

Krita normally selects the Freehand Brush tool when a document view is opened
or created. This extension switches to a configurable tool after a short delay.

Settings are available under Tools > Scripts > Default Tool On Open Settings...
Diagnostics are printed to stderr; start Krita from a terminal to see them.
"""

import sys
import traceback
from dataclasses import dataclass

from krita import Extension, Krita

try:  # Krita 6 (Qt 6)
    from PyQt6.QtCore import QTimer
    from PyQt6.QtWidgets import (
        QCheckBox,
        QComboBox,
        QDialog,
        QDialogButtonBox,
        QFormLayout,
        QLabel,
        QSpinBox,
        QVBoxLayout,
    )
except ImportError:  # Krita 5 (Qt 5)
    from PyQt5.QtCore import QTimer
    from PyQt5.QtWidgets import (
        QCheckBox,
        QComboBox,
        QDialog,
        QDialogButtonBox,
        QFormLayout,
        QLabel,
        QSpinBox,
        QVBoxLayout,
    )


GROUP = "DefaultToolOnOpen"
SETTINGS_ACTION_ID = "default_tool_on_open_settings"
DEFAULT_ACTION = "KritaShape/KisToolDyna"  # Dynamic Brush Tool
DEFAULT_DELAY_MS = 400
DEFAULT_RETRIES = 2
RETRY_INTERVAL_MS = 300


def log(message):
    print("[DefaultToolOnOpen] " + str(message), file=sys.stderr, flush=True)


def log_exception(message):
    log(message)
    traceback.print_exc(file=sys.stderr)


def _enum(owner, scope, name):
    """Handle scoped Qt 6 enums and their Qt 5 aliases."""
    try:
        return getattr(getattr(owner, scope), name)
    except AttributeError:
        return getattr(owner, name)


# ---------------------------------------------------------------------------
# Settings
# ---------------------------------------------------------------------------


@dataclass
class Settings:
    enabled: bool = True
    action_id: str = DEFAULT_ACTION
    delay_ms: int = DEFAULT_DELAY_MS
    retries: int = DEFAULT_RETRIES


def _clamped_int(value, default, low, high):
    try:
        parsed = int(str(value).strip())
    except (TypeError, ValueError):
        return default
    return max(low, min(high, parsed))


def load_settings():
    app = Krita.instance()

    def read(name, default):
        value = app.readSetting(GROUP, name, str(default))
        return str(default) if value is None else str(value)

    enabled_text = read("enabled", "true").strip().lower()
    return Settings(
        enabled=enabled_text not in ("false", "0", "no", "off"),
        action_id=read("action", DEFAULT_ACTION).strip() or DEFAULT_ACTION,
        delay_ms=_clamped_int(
            read("delay_ms", DEFAULT_DELAY_MS), DEFAULT_DELAY_MS, 0, 10000
        ),
        retries=_clamped_int(read("retries", DEFAULT_RETRIES), DEFAULT_RETRIES, 0, 10),
    )


def save_settings(settings):
    app = Krita.instance()
    app.writeSetting(GROUP, "enabled", "true" if settings.enabled else "false")
    app.writeSetting(GROUP, "action", settings.action_id)
    app.writeSetting(GROUP, "delay_ms", str(settings.delay_ms))
    app.writeSetting(GROUP, "retries", str(settings.retries))


# ---------------------------------------------------------------------------
# Extension
# ---------------------------------------------------------------------------


class DefaultToolOnOpenExtension(Extension):
    def __init__(self, parent):
        super().__init__(parent)
        self.app = Krita.instance()
        self.settings = load_settings()
        self._notifier = None
        self._retries_left = 0

        # A single-shot timer coalesces bursts of viewCreated signals. Do not
        # capture the View argument from viewCreated: Krita deletes its
        # temporary View wrapper immediately after emitting that signal.
        self._activation_timer = QTimer()
        self._activation_timer.setSingleShot(True)
        self._activation_timer.timeout.connect(self._activate_current_view)

    def setup(self):
        try:
            self._notifier = self.app.notifier()
            self._notifier.viewCreated.connect(self._on_view_created)
            log("Extension initialized; listening for newly created views.")
        except Exception:
            log_exception("Failed to connect to Krita's viewCreated signal.")

    def createActions(self, window):
        action = window.createAction(
            SETTINGS_ACTION_ID,
            "Default Tool On Open Settings...",
            "tools/scripts",
        )
        action.triggered.connect(self.show_settings)

    # ------------------------------------------------------------------
    # Automatic tool activation
    # ------------------------------------------------------------------

    def _on_view_created(self, _view):
        """Schedule a switch after Krita has finished creating the new view."""
        if not self.settings.enabled:
            return

        # Intentionally do not retain or use _view after this signal handler.
        self._retries_left = self.settings.retries
        self._activation_timer.start(self.settings.delay_ms)
        log(
            "New view detected; tool activation scheduled in "
            f"{self.settings.delay_ms} ms."
        )

    def _retry_or_stop(self, reason):
        if self._retries_left > 0 and self.settings.enabled:
            self._retries_left -= 1
            log(
                f"{reason}; retrying in {RETRY_INTERVAL_MS} ms "
                f"({self._retries_left} retries left)."
            )
            self._activation_timer.start(RETRY_INTERVAL_MS)
        else:
            log(f"Could not activate tool: {reason}")

    def _activate_current_view(self):
        if not self.settings.enabled:
            return

        try:
            window = self.app.activeWindow()
            if window is None:
                self._retry_or_stop("there is no active Krita window")
                return

            # Query the active view now, rather than using the temporary View
            # wrapper received by the viewCreated signal.
            view = window.activeView()
            if view is None:
                self._retry_or_stop("the active window has no active document view")
                return

            action = self.app.action(self.settings.action_id)
            if action is None:
                self._retry_or_stop(
                    f"action ID {self.settings.action_id!r} was not found"
                )
                return

            if not action.isEnabled():
                self._retry_or_stop(
                    f"action ID {self.settings.action_id!r} is currently disabled"
                )
                return

            action.trigger()
            log(f"Activated tool action: {self.settings.action_id}")

        except Exception:
            log_exception("An error occurred while activating the configured tool.")
            self._retry_or_stop("tool activation raised an exception")

    # ------------------------------------------------------------------
    # Settings dialog
    # ------------------------------------------------------------------

    def _available_tool_actions(self):
        """Return tool action IDs exposed by the currently active main window."""
        found = {}
        try:
            for action in self.app.actions():
                action_id = action.objectName().strip()
                if not action_id.startswith("KritaShape/"):
                    continue
                label = action.text().replace("&", "").strip()
                found[action_id] = label or action_id
        except Exception:
            log_exception("Could not enumerate Krita tool actions.")

        return sorted(
            ((label, action_id) for action_id, label in found.items()),
            key=lambda item: (item[0].casefold(), item[1].casefold()),
        )

    def show_settings(self, _checked=False):
        active_window = self.app.activeWindow()
        parent_widget = active_window.qwindow() if active_window is not None else None

        dialog = QDialog(parent_widget)
        dialog.setWindowTitle("Default Tool On Open Settings")
        dialog.setMinimumWidth(440)

        layout = QVBoxLayout(dialog)
        form = QFormLayout()
        layout.addLayout(form)

        enabled_checkbox = QCheckBox("Enable automatic tool switching")
        enabled_checkbox.setChecked(self.settings.enabled)
        form.addRow(enabled_checkbox)

        action_combo = QComboBox()
        action_combo.setEditable(True)
        action_combo.setInsertPolicy(
            _enum(QComboBox, "InsertPolicy", "NoInsert")
        )

        for label, action_id in self._available_tool_actions():
            action_combo.addItem(f"{label} — {action_id}", action_id)

        # Preserve a saved ID even if it is not present in the current window's
        # action list. The editable combo also permits entering an ID manually.
        saved_index = action_combo.findData(self.settings.action_id)
        if saved_index < 0:
            action_combo.addItem(self.settings.action_id, self.settings.action_id)
            saved_index = action_combo.count() - 1
        action_combo.setCurrentIndex(saved_index)
        form.addRow("Tool action:", action_combo)

        delay_spin = QSpinBox()
        delay_spin.setRange(0, 10000)
        delay_spin.setSingleStep(50)
        delay_spin.setSuffix(" ms")
        delay_spin.setValue(self.settings.delay_ms)
        form.addRow("Initial delay:", delay_spin)

        retries_spin = QSpinBox()
        retries_spin.setRange(0, 10)
        retries_spin.setValue(self.settings.retries)
        form.addRow("Retry attempts:", retries_spin)

        help_label = QLabel(
            "Choose a tool from the list or enter a Krita action ID manually. "
            "For example: KritaShape/KisToolDyna. Changes take effect "
            "immediately and are saved in Krita's settings."
        )
        help_label.setWordWrap(True)
        layout.addWidget(help_label)

        ok_button = _enum(QDialogButtonBox, "StandardButton", "Ok")
        cancel_button = _enum(QDialogButtonBox, "StandardButton", "Cancel")
        buttons = QDialogButtonBox(ok_button | cancel_button, dialog)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)

        execute_dialog = getattr(dialog, "exec", None)
        if execute_dialog is None:  # Older PyQt5 builds
            execute_dialog = dialog.exec_
        accepted = _enum(QDialog, "DialogCode", "Accepted")
        if execute_dialog() != accepted:
            return

        current_text = action_combo.currentText().strip()
        current_index = action_combo.currentIndex()
        if (
            current_index >= 0
            and current_text == action_combo.itemText(current_index)
        ):
            selected_id = action_combo.itemData(current_index)
            action_id = str(selected_id).strip() if selected_id else current_text
        else:
            # The user typed a custom action ID into the editable combo.
            action_id = current_text

        if not action_id:
            action_id = DEFAULT_ACTION

        self.settings = Settings(
            enabled=enabled_checkbox.isChecked(),
            action_id=action_id,
            delay_ms=delay_spin.value(),
            retries=retries_spin.value(),
        )
        save_settings(self.settings)

        if not self.settings.enabled:
            self._activation_timer.stop()

        log(
            "Settings saved: "
            f"enabled={self.settings.enabled}, "
            f"action={self.settings.action_id!r}, "
            f"delay_ms={self.settings.delay_ms}, "
            f"retries={self.settings.retries}."
        )
