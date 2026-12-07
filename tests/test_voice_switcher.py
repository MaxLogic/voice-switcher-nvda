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


PLUGIN_PATH = Path(__file__).resolve().parents[1] / "addon/globalPlugins/maxlogicVoiceSwitcher.py"


class _Dialog(object):
    def __init__(self, *args, **kwargs):
        self.shown = False
        self.raised = 0
        self.list_focused = 0

        self.ended = []
        self.destroyed = False

    def IsShown(self): return self.shown
    def IsModal(self): return self.shown
    def EndModal(self, result): self.ended.append(result)
    def Raise(self): self.raised += 1
    def focusPresetList(self): self.list_focused += 1
    def Destroy(self): self.shown, self.destroyed = False, True


class _SynthSection(object):
    """Like NVDA's AggregatedSection for one synth: a view, not a dict."""

    def __init__(self, values):
        self.values = dict(values)
        self._cache = {}

    def dict(self):
        return dict(self.values)


class _SpeechSection(object):
    """Like config.conf["speech"]: NVDA's aggregated view over the speech section of each active profile.

    As in NVDA, a synth section only accepts a dict, a write goes to the most recently activated
    profile, the view caches what it built, and nothing can be deleted through it.
    """

    def __init__(self, conf_profiles):
        self._conf_profiles = conf_profiles
        self._cache = {}

    @property
    def profiles(self):
        return [profile.get("speech") for profile in self._conf_profiles]

    def __getitem__(self, name):
        if name not in self._cache:
            stored = [section[name] for section in self.profiles if section is not None and name in section]
            values = {}
            for section_values in stored:
                values.update(section_values)
            self._cache[name] = _SynthSection(values) if stored else KeyError
        if self._cache[name] is KeyError:
            raise KeyError(name)
        return self._cache[name]

    def __contains__(self, name):
        try:
            self[name]
        except KeyError:
            return False
        return True

    def isSet(self, name):
        return any(section is not None and name in section for section in self.profiles)

    def __setitem__(self, name, value):
        if not isinstance(value, dict):
            raise ValueError("Value must be a section")
        self._conf_profiles[-1].setdefault("speech", {})[name] = dict(value)
        self._cache.pop(name, None)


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


class _CallLater(object):
    """wx.CallLater that fires only when the test says the delay has passed."""
    started = []

    def __init__(self, millis, fn, *args):
        self.fn, self.args = fn, args
        self.Start(millis)

    def Start(self, millis=None):
        self.millis, self.running = millis, True
        _CallLater.started.append(millis)

    def Stop(self):
        self.running = False

    def IsRunning(self):
        return self.running

    def fire(self):
        self.running = False
        self.fn(*self.args)


def load_plugin(config_dir, conf=None, synths=None):
    class _Base(object):
        def __init__(self, *args, **kwargs): pass
        def terminate(self): pass

    wx = types.SimpleNamespace(
        Dialog=_Base, Accessible=_Base, CallAfter=lambda fn, *args: fn(*args),
        CallLater=_CallLater, NOT_FOUND=-1, ID_CANCEL=5101,
        WXK_DOWN=317, WXK_RETURN=13, WXK_NUMPAD_ENTER=370, WXK_F1=340, WXK_ESCAPE=27, WXK_F2=341, WXK_DELETE=127,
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

    def test_an_addon_can_save_a_voice_without_switching_the_active_synth(self):
        preset = self.module.save_voice_preset(
            name="Heart",
            synth="maxlogic_kokoro",
            settings={"voice": "af_heart"},
            voice_name="Heart",
        )

        self.assertEqual(preset["settings"], {"voice": "af_heart"})
        with open(self.path, encoding="utf-8") as handle:
            saved = json.load(handle)["presets"]["Heart"]
        self.assertEqual((saved["synth"], saved["voice_name"]), ("maxlogic_kokoro", "Heart"))

    def test_invalid_json_shapes_do_not_break_startup_or_lose_the_original(self):
        for payload in ([], None, {"presets": []}):
            with self.subTest(payload=payload), tempfile.TemporaryDirectory() as folder:
                path = Path(folder) / "presets.json"
                original = json.dumps(payload)
                path.write_text(original, encoding="utf-8")
                store = self.module.PresetStore(str(path))
                store.load()
                self.assertEqual(store.presets, {})
                store.save()
                backups = list(Path(folder).glob("presets.json.unreadable-*"))
                self.assertEqual(len(backups), 1)
                self.assertEqual(backups[0].read_text(encoding="utf-8"), original)

    def test_an_addon_cannot_replace_a_named_preset_without_saying_so(self):
        self.module.save_voice_preset(
            name="Heart", synth="maxlogic_kokoro", settings={"voice": "af_heart"}
        )

        with self.assertRaises(self.module.DuplicatePresetNameError):
            self.module.save_voice_preset(
                name="Heart", synth="maxlogic_xtts_v2", settings={"voice": "heart"}
            )

        with open(self.path, encoding="utf-8") as handle:
            saved = json.load(handle)["presets"]["Heart"]
        self.assertEqual(saved["synth"], "maxlogic_kokoro")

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

    def test_unloading_the_plugin_closes_its_open_dialog(self):
        def unload():
            self.plugin.terminate()

        with patch.object(self.module, "PresetManagerDialog", _Dialog):
            self.plugin = self.module.GlobalPlugin()
            self.during_modal.append(unload)
            self.plugin.script_showPresetManager(None)
        self.assertEqual(len(self.shown), 1)
        self.assertEqual(self.shown[0].ended, [self.module.wx.ID_CANCEL], "the dialog stayed open after its plugin was unloaded")

    def test_a_dialog_queued_before_the_plugin_was_unloaded_never_opens(self):
        # wx runs the queued call after NVDA has reloaded its plugins.
        queued = []
        with (
            patch.object(self.module, "PresetManagerDialog", _Dialog),
            patch.object(self.module.wx, "CallAfter", lambda fn, *args: queued.append(fn)),
        ):
            plugin = self.module.GlobalPlugin()
            plugin.script_showPresetManager(None)
            dialog = plugin._dialog
            plugin.terminate()
            queued.pop()()
        self.assertEqual(self.shown, [], "a dialog of the unloaded plugin opened")
        self.assertTrue(dialog.destroyed, "the unopened dialog was left behind")

    def test_unloading_the_plugin_without_a_dialog_is_quiet(self):
        plugin = self.module.GlobalPlugin()
        plugin.terminate()
        self.assertIsNone(self.module._active_plugin)



class _Conf(object):
    def __init__(self, base_profile):
        self.profiles = [base_profile]
        self.speech = _SpeechSection(self.profiles)

    def __getitem__(self, key):
        return {"speech": self.speech}[key]


class ApplyPresetTests(unittest.TestCase):
    AGNIESZKA = r"HKEY_LOCAL_MACHINE\SOFTWARE\Microsoft\Speech\Voices\Tokens\IVONA 2 Voice Agnieszka22"

    def setUp(self):
        translate = patch.object(builtins, "_", lambda text: text, create=True)
        translate.start()
        self.addCleanup(translate.stop)
        xtts = {"voice": "Poon1", "rate": 50}
        # NVDA's base profile only has a section for a synth once one of its settings was saved.
        self.base_profile = {"speech": {"maxlogicXTTSv2": dict(xtts)}}
        self.conf = _Conf(self.base_profile)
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
        self.assertEqual(self.base_profile, {"speech": {"maxlogicXTTSv2": {"voice": "Poon1", "rate": 50}}})

    def test_a_rejected_preset_for_the_active_synth_restores_its_settings(self):
        preset = {"name": "Gone", "synth": "maxlogicXTTSv2", "settings": {"voice": "A removed voice", "rate": 10}}
        self.assertFalse(self.module.apply_preset(preset))
        self.assertEqual((self.synths.active.name, self.synths.active.voice), ("maxlogicXTTSv2", "Poon1"))
        self.assertEqual(self.base_profile, {"speech": {"maxlogicXTTSv2": {"voice": "Poon1", "rate": 50}}})

    def spoken_when_applying(self, preset):
        spoken = []
        with patch.object(self.module.ui, "message", spoken.append):
            self.assertFalse(self.module.apply_preset(preset))
        return spoken

    def test_a_missing_voice_is_named_in_the_failure_message(self):
        preset = dict(self.preset("A voice no synth has"), voice_name="Agnieszka")
        self.assertEqual(
            self.spoken_when_applying(preset),
            ["The preset could not be applied: the voice Agnieszka is not available."],
        )

    def test_a_missing_synthesizer_is_named_in_the_failure_message(self):
        preset = {"name": "Old", "synth": "removedSynth", "settings": {"voice": "v1"}}
        self.assertEqual(
            self.spoken_when_applying(preset),
            ["The preset could not be applied: the synthesizer removedSynth could not be loaded."],
        )
        self.assertEqual((self.synths.active.name, self.synths.active.voice), ("maxlogicXTTSv2", "Poon1"))

    def test_a_rejected_preset_leaves_nothing_in_an_active_named_profile(self):
        # NVDA writes changed settings to the most recently activated profile, here one named "work".
        work_profile = {"speech": {}}
        self.conf.profiles.append(work_profile)
        self.assertFalse(self.module.apply_preset(self.preset("A voice no synth has")))
        self.assertEqual(work_profile, {"speech": {}}, "the failed attempt left settings in the named profile")
        self.assertEqual(self.base_profile, {"speech": {"maxlogicXTTSv2": {"voice": "Poon1", "rate": 50}}})
        self.assertEqual((self.synths.active.name, self.synths.active.voice), ("maxlogicXTTSv2", "Poon1"))
        self.assertNotIn("sapi5", self.conf.speech)
        self.assertNotIn("sapi5_32", self.conf.speech)

    def test_a_preset_loads_when_nvda_has_never_saved_speech_settings(self):
        # A new NVDA configuration has no speech section in its base profile.
        self.base_profile.clear()
        self.assertTrue(self.module.apply_preset(self.preset("Microsoft Zira")))
        self.assertEqual((self.synths.active.name, self.synths.active.voice), ("sapi5", "Microsoft Zira"))
        self.assertEqual(self.base_profile["speech"]["sapi5"], {"voice": "Microsoft Zira", "rate": 80})


def _row(name, voice="Zira", speed=50):
    return "%s | Voice: %s | Speed: %s%%" % (name, voice, speed)


class FilterSyntaxTests(unittest.TestCase):
    """The preset filter understands a subset of Everything Search syntax."""

    def setUp(self):
        translate = patch.object(builtins, "_", lambda text: text, create=True)
        translate.start()
        self.addCleanup(translate.stop)
        self.module, __, __, patcher = load_plugin(tempfile.gettempdir())
        self.addCleanup(patcher.stop)

    def matches(self, query, *fields):
        return self.module.preset_matches(query, *fields)

    def test_an_empty_filter_shows_everything(self):
        self.assertTrue(self.matches("", _row("Reading")))
        self.assertTrue(self.matches("   ", _row("Reading")))

    def test_space_means_all_words_must_match_ignoring_case(self):
        self.assertTrue(self.matches("READ zira", _row("Reading")))
        self.assertFalse(self.matches("read agnieszka", _row("Reading")))

    def test_a_bar_means_either_side(self):
        for query in ("agn | zira", "agn|zira", "zira |agn"):
            self.assertTrue(self.matches(query, _row("Agnieszka", voice="Agnieszka")), query)
            self.assertTrue(self.matches(query, _row("Reading")), query)
            self.assertFalse(self.matches(query, _row("News", voice="David")), query)

    def test_a_bar_binds_tighter_than_a_space(self):
        self.assertTrue(self.matches("polish agn|zira", _row("Polish", voice="Zira")))
        self.assertFalse(self.matches("polish agn|zira", _row("English", voice="Zira")))

    def test_an_exclamation_mark_excludes_a_word(self):
        self.assertFalse(self.matches("!sapi", _row("Reading"), "sapi5"))
        self.assertTrue(self.matches("!sapi", _row("Reading"), "espeak"))

    def test_quotes_search_an_exact_phrase(self):
        self.assertTrue(self.matches('"voice: zira"', _row("Reading")))
        self.assertFalse(self.matches('"reading zira"', _row("Reading")))
        self.assertTrue(self.matches('"a | b"', _row("a | b")))

    def test_angle_brackets_group_terms(self):
        query = "<agn | zira> !32"
        self.assertTrue(self.matches(query, _row("Polish", voice="Agnieszka"), "sapi5"))
        self.assertFalse(self.matches(query, _row("Polish", voice="Agnieszka"), "sapi5_32"))
        self.assertFalse(self.matches(query, _row("News", voice="David"), "sapi5"))

    def test_a_wildcard_word_must_match_a_whole_field(self):
        row = _row("Agnieszka", voice="Agnieszka", speed=80)
        self.assertTrue(self.matches("agn*", row, "sapi5"))
        self.assertTrue(self.matches("*80%", row, "sapi5"))
        self.assertTrue(self.matches("sapi?", row, "sapi5"))
        self.assertFalse(self.matches("sapi?", row, "sapi5_32"))
        self.assertFalse(self.matches("zieszk*", row, "sapi5"))
        self.assertTrue(self.matches("*nie?zka*", row, "sapi5"))

    def test_wildcards_inside_quotes_are_plain_characters(self):
        self.assertFalse(self.matches('"agn*"', _row("Agnieszka")))
        self.assertTrue(self.matches('"agn*"', _row("agn* test")))

    def test_case_modifier_makes_a_word_case_sensitive(self):
        self.assertTrue(self.matches("case:Zira", _row("Reading")))
        self.assertFalse(self.matches("case:zira", _row("Reading")))
        self.assertFalse(self.matches("case:<zira | agn>", _row("Agnieszka", voice="Zira")))

    def test_malformed_filters_never_raise(self):
        for query in ('"', '"read', "<", "<read", ">", "read>", "|", "||", "!", "!<", "<>", "case:", "case:<",
                      "*", "?", "<<<<", ">>|<<", "!" * 5000, "<" * 5000, '"\\', "[", "(", "\\"):
            try:
                self.module.preset_matches(query, _row("Reading"), "sapi5")
            except Exception as error:
                self.fail("%r raised %r" % (query[:20], error))

    def test_malformed_filters_are_read_leniently(self):
        self.assertTrue(self.matches('"voice: zi', _row("Reading")))
        self.assertTrue(self.matches("<read | agn", _row("Reading")))
        self.assertTrue(self.matches("read>", _row("Reading")))
        self.assertTrue(self.matches("read |", _row("Reading")))


class _ListBox(object):
    def __init__(self):
        self.items, self.selection, self.focused = [], -1, False

    def Clear(self):
        self.items, self.selection = [], -1

    def Append(self, text):
        self.items.append(text)

    def SetSelection(self, index):
        self.selection = index

    def GetSelection(self):
        return self.selection

    def SetFocus(self):
        self.focused = True


class _Control(object):
    def __init__(self, value=""):
        self.value, self.enabled, self.focused = value, True, False

    def GetValue(self):
        return self.value

    def ChangeValue(self, value):
        self.value = value

    def Enable(self, enable=True):
        self.enabled = enable

    def SetFocus(self):
        self.focused = True


class _Store(object):
    def __init__(self, presets):
        self.presets = {
            name: {"name": name, "synth": synth, "settings": {}, "voice_name": voice, "rate": 50}
            for name, voice, synth in presets
        }

    def get_sorted_items(self):
        return sorted(self.presets.items(), key=lambda item: item[0].casefold())


class PresetFilterDialogTests(unittest.TestCase):
    """Typing in the filter narrows the preset list after a short pause."""

    def setUp(self):
        translate = patch.object(builtins, "_", lambda text: text, create=True)
        translate.start()
        self.addCleanup(translate.stop)
        self.module, __, __, patcher = load_plugin(tempfile.gettempdir())
        self.addCleanup(patcher.stop)
        self.messages = []
        self.module.ui.message = self.messages.append
        _CallLater.started = []
        dialog = self.module.PresetManagerDialog.__new__(self.module.PresetManagerDialog)
        dialog.store = _Store([
            ("Agnieszka", "Agnieszka", "sapi5_32"),
            ("News", "David", "sapi5"),
            ("Reading", "Zira", "sapi5"),
        ])
        dialog.listBox = _ListBox()
        dialog.filterEdit = _Control()
        dialog.loadButton, dialog.saveButton = _Control(), _Control()
        dialog.renameButton, dialog.deleteButton = _Control(), _Control()
        dialog._entries = []
        dialog._filterQuery = ""
        dialog._filterTimer = None
        dialog.refresh_list()
        self.dialog = dialog

    def type(self, text):
        self.dialog.filterEdit.value = text
        self.dialog.onFilterTextChanged(None)

    def visible(self):
        return [name for name, __ in self.dialog._entries]

    def selected(self):
        return self.dialog._entries[self.dialog.listBox.selection][0]

    def test_the_list_changes_only_after_the_pause(self):
        self.type("zira")
        self.assertEqual(len(self.visible()), 3)
        self.assertTrue(150 <= _CallLater.started[-1] <= 250, _CallLater.started)
        self.dialog._filterTimer.fire()
        self.assertEqual(self.visible(), ["Reading"])
        self.assertEqual(len(self.dialog.listBox.items), 1)

    def test_each_keystroke_restarts_the_same_pause(self):
        self.type("s")
        timer = self.dialog._filterTimer
        self.type("sapi5_")
        self.assertIs(self.dialog._filterTimer, timer)
        self.assertEqual(len(_CallLater.started), 2)
        timer.fire()
        self.assertEqual(self.visible(), ["Agnieszka"])

    def test_the_selected_preset_stays_selected_while_it_matches(self):
        self.dialog.listBox.selection = 2
        self.type("sapi5 !32")
        self.dialog._filterTimer.fire()
        self.assertEqual(self.selected(), "Reading")
        self.type("david")
        self.dialog._filterTimer.fire()
        self.assertEqual(self.selected(), "News")

    def test_no_match_empties_the_list_and_disables_the_preset_buttons(self):
        self.type("nothing like this")
        self.dialog._filterTimer.fire()
        self.assertEqual((self.visible(), self.dialog.listBox.items), ([], []))
        self.assertEqual(
            (self.dialog.loadButton.enabled, self.dialog.renameButton.enabled, self.dialog.deleteButton.enabled),
            (False, False, False),
        )
        self.assertEqual(self.messages, ["No presets match the filter."])
        self.dialog.onLoad(None)
        self.dialog.onRename(None)
        self.dialog.onDelete(None)
        self.dialog.focusPresetList()
        self.assertTrue(self.dialog.filterEdit.focused)

    def test_clearing_the_filter_shows_every_preset_again(self):
        self.type("zira")
        self.dialog._filterTimer.fire()
        self.type("")
        self.dialog._filterTimer.fire()
        self.assertEqual(self.visible(), ["Agnieszka", "News", "Reading"])
        self.assertEqual(self.selected(), "Reading")

    def test_a_pending_filter_is_applied_before_moving_to_the_list(self):
        self.type("david")
        self.dialog.applyPendingFilter()
        self.assertEqual(self.visible(), ["News"])
        self.assertFalse(self.dialog._filterTimer.IsRunning())

    def press_in_filter(self, key, focus=None):
        skipped = []
        event = types.SimpleNamespace(HasAnyModifiers=lambda: False, GetKeyCode=lambda: key, Skip=lambda: skipped.append(key))
        with patch.object(_Focus, "window", focus or self.dialog.filterEdit):
            self.dialog.onDialogCharHook(event)
        return bool(skipped)

    def test_escape_clears_the_filter_instead_of_closing(self):
        self.type("zira")
        self.dialog._filterTimer.fire()
        for focus in (self.dialog.filterEdit, self.dialog.listBox):
            with self.subTest(focus=type(focus).__name__):
                self.type("zira")
                self.dialog._filterTimer.fire()
                closes = self.press_in_filter(self.module.wx.WXK_ESCAPE, focus)
                self.assertFalse(closes, "Escape closed the dialog while the list was filtered")
                self.assertEqual(self.dialog.filterEdit.value, "")
                self.assertEqual(self.visible(), ["Agnieszka", "News", "Reading"])
                self.assertEqual(self.selected(), "Reading")
                self.assertEqual(self.messages[-1], "Filter cleared")

    def test_escape_clears_a_filter_still_waiting_for_the_pause(self):
        self.type("zira")
        self.assertFalse(self.press_in_filter(self.module.wx.WXK_ESCAPE))
        self.assertEqual(self.dialog.filterEdit.value, "")
        self.assertFalse(self.dialog._filterTimer.IsRunning())
        self.assertEqual(len(self.visible()), 3)

    def test_escape_without_a_filter_closes_the_dialog(self):
        self.assertTrue(self.press_in_filter(self.module.wx.WXK_ESCAPE))
        self.assertTrue(self.press_in_filter(self.module.wx.WXK_ESCAPE, self.dialog.listBox))

    def test_the_help_icon_is_an_svg_drawn_in_the_given_colour(self):
        import xml.etree.ElementTree as ElementTree
        svg = self.module.help_icon_svg("#123456")
        root = ElementTree.fromstring(svg)
        self.assertTrue(root.tag.endswith("svg"))
        self.assertIn("#123456", svg)
        # wx draws SVG with NanoSVG, which cannot render text.
        self.assertNotIn("<text", svg)

    def test_down_arrow_in_the_filter_moves_to_the_filtered_list(self):
        self.type("david")
        self.press_in_filter(self.module.wx.WXK_DOWN)
        self.assertEqual(self.visible(), ["News"])
        self.assertTrue(self.dialog.listBox.focused)

    def test_enter_in_the_filter_loads_the_first_match_of_what_was_typed(self):
        loaded = []
        self.dialog.onLoad = lambda event, closeAfterLoad=False: loaded.append((self.selected(), closeAfterLoad))
        self.type("david")
        self.press_in_filter(self.module.wx.WXK_RETURN)
        self.assertEqual(loaded, [("News", True)])

    def test_a_saved_preset_hidden_by_the_filter_clears_the_filter(self):
        self.type("zira")
        self.dialog._filterTimer.fire()
        self.dialog.store.presets["New"] = {"name": "New", "synth": "espeak", "settings": {}, "voice_name": "Max", "rate": 50}
        self.dialog.showPreset("New")
        self.assertEqual(self.dialog.filterEdit.value, "")
        self.assertEqual(self.selected(), "New")

    def test_deletion_selects_a_neighbor_and_moves_focus_off_the_delete_button(self):
        self.dialog.store = self.module.PresetStore("unused")
        for name in ("A", "B", "C"):
            self.dialog.store.add({"name": name, "synth": "test", "settings": {}})
        self.dialog.refresh_list(select_name="B")
        self.dialog._save_store = lambda: True
        for key in ("YES", "YES_NO", "NO_DEFAULT", "ICON_QUESTION"):
            setattr(self.module.wx, key, 1)
        self.module.gui.messageBox = lambda *args: self.module.wx.YES
        self.dialog.onDelete(None)
        self.assertEqual(self.selected(), "C")
        self.assertTrue(self.dialog.listBox.focused)
        self.dialog.onDelete(None)
        self.assertEqual(self.selected(), "A")
        self.dialog.onDelete(None)
        self.assertEqual(self.visible(), [])
        self.assertTrue(self.dialog.saveButton.focused)


if __name__ == "__main__":
    unittest.main()
