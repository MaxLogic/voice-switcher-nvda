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

    def IsShown(self): return self.shown
    def Raise(self): self.raised += 1
    def SetFocus(self): pass
    def Destroy(self): self.shown = False


def load_plugin(config_dir):
    class _Base(object):
        def __init__(self, *args, **kwargs): pass

    wx = types.SimpleNamespace(Dialog=_Base, CallAfter=lambda fn, *args: fn(*args))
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

    def test_pressing_the_gesture_again_brings_back_the_open_dialog(self):
        with patch.object(self.module, "PresetManagerDialog", _Dialog):
            plugin = self.module.GlobalPlugin()
            self.during_modal.append(lambda: plugin.script_showPresetManager(None))
            plugin.script_showPresetManager(None)
        self.assertEqual(len(self.shown), 1, "a second preset dialog opened on top of the first")
        self.assertEqual(self.shown[0].raised, 1)


if __name__ == "__main__":
    unittest.main()
