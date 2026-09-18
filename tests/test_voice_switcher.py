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


class _SynthSection(object):
    """Like NVDA's AggregatedSection for one synth: a view, not a dict."""

    def __init__(self, values):
        self.values = dict(values)
        self._cache = {}

    def dict(self):
        return dict(self.values)


class _SpeechSection(object):
    """Like config.conf["speech"]: a synth section only accepts a dict."""

    def __init__(self, synths):
        self.synths = {name: _SynthSection(values) for name, values in synths.items()}

    def __getitem__(self, name):
        return self.synths[name]

    def __contains__(self, name):
        return name in self.synths

    def isSet(self, name):
        return name in self.synths

    def __setitem__(self, name, value):
        if not isinstance(value, dict):
            raise ValueError("Value must be a section")
        self.synths[name] = _SynthSection(value)


class _Synth(object):
    def __init__(self, name, voices, conf):
        self.name = name
        self.availableVoices = dict.fromkeys(voices, None)
        self._conf = conf
        self.voice = None

    def loadSettings(self, onlyChanged=False):
        self.voice = self._conf["speech"][self.name].values.get("voice")

    def saveSettings(self):
        pass


class _Synths(object):
    """NVDA's synth handler with a few installed synths and the voices each one has."""

    def __init__(self, conf, installed, active):
        self.conf = conf
        self.installed = installed
        self.active = None
        self.setSynth(active)

    def getSynth(self):
        return self.active

    def setSynth(self, name):
        if name not in self.installed:
            return False
        self.active = _Synth(name, self.installed[name], self.conf)
        self.active.loadSettings()
        return True


class _Focus(object):
    """Where the keyboard focus is: a control inside the dialog, or elsewhere."""
    window = None


def load_plugin(config_dir, conf=None, synths=None):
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
        "config": types.SimpleNamespace(getUserDefaultConfigPath=lambda: config_dir, conf=conf),
        "gui": types.SimpleNamespace(mainFrame=None, displayDialogAsModal=display),
        "scriptHandler": types.SimpleNamespace(script=lambda **kwargs: (lambda fn: fn)),
        "synthDriverHandler": synths or types.SimpleNamespace(getSynth=lambda: None),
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



class _Conf(object):
    def __init__(self, speech, base_profile):
        self.speech = speech
        self.profiles = [base_profile]

    def __getitem__(self, key):
        return {"speech": self.speech}[key]


class ApplyPresetTests(unittest.TestCase):
    AGNIESZKA = "HKEY_LOCAL_MACHINE\SOFTWARE\Microsoft\Speech\Voices\Tokens\IVONA 2 Voice Agnieszka22"

    def setUp(self):
        translate = patch.object(builtins, "_", lambda text: text, create=True)
        translate.start()
        self.addCleanup(translate.stop)
        xtts = {"voice": "Poon1", "rate": 50}
        # NVDA's base profile only has a section for a synth once one of its settings was saved.
        self.base_profile = {"speech": {"maxlogicXTTSv2": dict(xtts)}}
        self.conf = _Conf(_SpeechSection({"maxlogicXTTSv2": xtts}), self.base_profile)
        self.synths = _Synths(self.conf, {
            "maxlogicXTTSv2": ["Poon1"],
            "sapi5": ["Microsoft Zira"],
            "sapi5_32": [self.AGNIESZKA],
        }, active="maxlogicXTTSv2")
        self.module, __, __, patcher = load_plugin(tempfile.gettempdir(), self.conf, self.synths)
        self.addCleanup(patcher.stop)

    def preset(self, voice):
        return {"name": "Agnieszka", "synth": "sapi5", "settings": {"voice": voice, "rate": 80}}

    def test_a_sapi5_preset_switches_to_a_synth_without_saved_settings(self):
        self.assertTrue(self.module.apply_preset(self.preset(self.AGNIESZKA)))
        self.assertEqual((self.synths.active.name, self.synths.active.voice), ("sapi5_32", self.AGNIESZKA))

    def test_a_preset_that_cannot_be_applied_restores_the_previous_voice(self):
        self.assertFalse(self.module.apply_preset(self.preset("A voice no synth has")))
        self.assertEqual((self.synths.active.name, self.synths.active.voice), ("maxlogicXTTSv2", "Poon1"))
        self.assertEqual(self.conf.speech["maxlogicXTTSv2"].dict(), {"voice": "Poon1", "rate": 50})


if __name__ == "__main__":
    unittest.main()
