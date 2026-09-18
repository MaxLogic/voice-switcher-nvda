"""Voice Switcher must never lose saved presets or stack preset dialogs."""
import builtins
import importlib.util
import json
import logging
import os
from pathlib import Path
import sys
import tempfile
import types
import unittest
from unittest.mock import patch


PLUGIN_PATH = Path(__file__).resolve().parents[1] / "addon/globalPlugins/voiceSwitcher.py"


class _Dialog(object):
    def __init__(self, *args, **kwargs):
        self.shown = False
        self.raised = 0
        self.list_focused = 0

    def IsShown(self): return self.shown
    def Raise(self): self.raised += 1
    def focusPresetList(self): self.list_focused += 1
    def Destroy(self): self.shown = False


class _Focus(object):
    """Where the keyboard focus is: a control inside the dialog, or elsewhere."""
    window = None


def load_plugin(config_dir):
    class _Base(object):
        def __init__(self, *args, **kwargs): pass

    wx = types.SimpleNamespace(
        Dialog=_Base, CallAfter=lambda fn, *args: fn(*args),
        Window=types.SimpleNamespace(FindFocus=lambda: _Focus.window),
        GetTopLevelParent=lambda window: getattr(window, "top", None),
    )
    shown = []
    during_modal = []

    def display(dialog):
        # The real call blocks in ShowModal. Gestures pressed meanwhile run inside it.
        dialog.shown = True
        shown.append(dialog)
        while during_modal:
            during_modal.pop(0)()

    boundary = {
        "logHandler": types.SimpleNamespace(log=logging.getLogger("test")),
        "addonHandler": types.SimpleNamespace(initTranslation=lambda: None),
        "config": types.SimpleNamespace(getUserDefaultConfigPath=lambda: config_dir),
        "gui": types.SimpleNamespace(mainFrame=None, displayDialogAsModal=display),
        "scriptHandler": types.SimpleNamespace(script=lambda **kwargs: (lambda fn: fn)),
        "synthDriverHandler": types.SimpleNamespace(getSynth=lambda: None),
        "ui": types.SimpleNamespace(message=lambda text: None),
        "wx": wx,
        "globalPluginHandler": types.SimpleNamespace(GlobalPlugin=_Base),
    }
    patcher = patch.dict(sys.modules, boundary)
    patcher.start()
    spec = importlib.util.spec_from_file_location("voice_switcher_under_test", PLUGIN_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module, shown, during_modal, patcher


class VoiceSwitcherTests(unittest.TestCase):
    def setUp(self):
        self.config = tempfile.TemporaryDirectory(prefix="voice-switcher-test-")
        self.addCleanup(self.config.cleanup)
        translate = patch.object(builtins, "_", lambda text: text, create=True)
        translate.start()
        self.addCleanup(translate.stop)
        self.module, self.shown, self.during_modal, patcher = load_plugin(self.config.name)
        self.addCleanup(patcher.stop)
        self.path = os.path.join(self.config.name, "voice-switcher-presets.json")

    def test_an_unreadable_preset_file_is_kept_instead_of_overwritten(self):
        with open(self.path, "w", encoding="utf-8") as handle:
            handle.write('{"presets": {"Reading": {"synth": "espeak", "settings": {}}')  # cut off
        store = self.module.PresetStore(self.path)
        store.load()
        store.add({"name": "New", "synth": "espeak", "settings": {}, "voice_name": None, "rate": None})
        store.save()
        kept = [name for name in os.listdir(self.config.name) if name.startswith("voice-switcher-presets.json.")]
        self.assertTrue(kept, "the unreadable presets file was overwritten")
        with open(os.path.join(self.config.name, kept[0]), encoding="utf-8") as handle:
            self.assertIn("Reading", handle.read())
        with open(self.path, encoding="utf-8") as handle:
            self.assertIn("New", json.load(handle)["presets"])

    def press_again_while_open(self, focus_inside):
        def press():
            dialog = self.shown[0]
            _Focus.window = types.SimpleNamespace(top=dialog if focus_inside else object())
            self.plugin.script_showPresetManager(None)

        with patch.object(self.module, "PresetManagerDialog", _Dialog):
            self.plugin = self.module.GlobalPlugin()
            self.during_modal.append(press)
            self.plugin.script_showPresetManager(None)
        self.addCleanup(setattr, _Focus, "window", None)
        self.assertEqual(len(self.shown), 1, "a second preset dialog opened on top of the first")
        return self.shown[0]

    def test_the_gesture_returns_focus_to_the_open_dialog(self):
        dialog = self.press_again_while_open(focus_inside=False)
        self.assertEqual((dialog.raised, dialog.list_focused), (1, 1))

    def test_the_gesture_leaves_focus_alone_inside_the_open_dialog(self):
        dialog = self.press_again_while_open(focus_inside=True)
        self.assertEqual((dialog.raised, dialog.list_focused), (0, 0), "focus moved inside the dialog")


if __name__ == "__main__":
    unittest.main()
