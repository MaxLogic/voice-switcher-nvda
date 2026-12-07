import json
import os
import re
import time
from copy import deepcopy

from logHandler import log

import addonHandler
import config
import gui
import scriptHandler
import synthDriverHandler
import ui
import wx
from globalPluginHandler import GlobalPlugin as BaseGlobalPlugin


addonHandler.initTranslation()


PERSISTENCE_FILE = os.path.join(config.getUserDefaultConfigPath(), "voice-switcher-presets.json")
APPLY_ORDER = ("voice", "language", "variant", "rate", "rateBoost", "pitch", "inflection", "volume")
FALLBACK_SETTING_IDS = APPLY_ORDER
LEGACY_SAPI5_FALLBACK_SYNTH = "sapi5_32"
NOISY_VOICE_TOKENS = (
	"desktop",
	"mobile",
	"multilingual",
	"online",
	"offline",
	"tts",
	"voice",
)
VOICE_VENDOR_PREFIXES = (
	"microsoft",
	"rhvoice",
	"vocalizer expressive",
	"vocalizer",
	"espeak ng",
	"espeak",
	"eloquence",
	"ibm",
	"acapela",
	"onecore",
	"sapi5",
	"sapi",
)
MISSING_SETTING = object()
_active_plugin = None


class DuplicatePresetNameError(ValueError):
	pass


def _get_synth():
	return synthDriverHandler.getSynth()


def _voice_display_name(synth, voice_id, stored_voice_name=None):
	voices = getattr(synth, "availableVoices", {}) or {}
	voice_info = voices.get(voice_id)
	if voice_info is not None:
		return voice_info.displayName
	if stored_voice_name:
		return stored_voice_name
	if voice_id:
		return str(voice_id)
	return _("Unknown voice")


def _format_rate(rate):
	if rate is None:
		return _("unknown")
	return f"{rate}%"


def _clean_voice_name(voice_name):
	if not voice_name:
		return _("Unknown voice")

	name = voice_name.strip()
	name = re.sub(r"\(([^)]*(?:khz|hz|bit|sample)[^)]*)\)", "", name, flags=re.IGNORECASE)
	name = re.sub(r"\[[^\]]*(?:khz|hz|bit|sample)[^\]]*\]", "", name, flags=re.IGNORECASE)
	name = name.split(" - ", 1)[0].strip()
	name = re.sub(r"\b\d+(?:\.\d+)?\s*(?:khz|hz|bit)\b", "", name, flags=re.IGNORECASE)
	for prefix in VOICE_VENDOR_PREFIXES:
		if name.casefold().startswith(prefix + " "):
			name = name[len(prefix):].strip()
			break
	words = [word for word in name.split() if word.casefold() not in NOISY_VOICE_TOKENS]
	name = " ".join(words).strip(" -_,")
	return name or voice_name.strip()


FILTER_DEBOUNCE_MS = 200
# Deeper nesting of "<" or "!" is ignored, so a pasted wall of brackets cannot exhaust the stack.
FILTER_MAX_NESTING = 32


def _filter_tokens(query):
	"""Split an Everything Search style filter into tokens. Unclosed quotes run to the end."""
	tokens = []
	index = 0
	length = len(query)
	while index < length:
		char = query[index]
		if char.isspace():
			index += 1
			continue
		if char in "|<>!":
			tokens.append((char, None))
			index += 1
			continue
		if query[index:index + 5].casefold() == "case:":
			tokens.append(("case", None))
			index += 5
			continue
		# A word runs to the next space or operator; quoted parts may contain both.
		parts = []
		while index < length:
			char = query[index]
			if char == '"':
				end = query.find('"', index + 1)
				if end == -1:
					end = length
				parts.append((query[index + 1:end], True))
				index = end + 1
				continue
			if char.isspace() or char in "|<>":
				break
			parts.append((char, False))
			index += 1
		tokens.append(("word", parts))
	return tokens


def _word_matcher(parts, caseSensitive):
	fold = (lambda text: text) if caseSensitive else str.casefold
	hasWildcard = any(not quoted and text in ("*", "?") for text, quoted in parts)
	if not hasWildcard:
		needle = fold("".join(text for text, quoted in parts))
		return lambda fields: any(needle in fold(field) for field in fields)
	# Like Everything, a word with a wildcard must match a whole field, not a part of it.
	pattern = []
	for text, quoted in parts:
		if not quoted and text == "*":
			pattern.append(".*")
		elif not quoted and text == "?":
			pattern.append(".")
		else:
			pattern.append(re.escape(fold(text)))
	regex = re.compile("".join(pattern), re.DOTALL)
	return lambda fields: any(regex.fullmatch(fold(field)) for field in fields)


class _FilterParser:
	"""Space is AND, "|" is OR and binds tighter, "!" is NOT, "<" and ">" group. Stray operators are ignored."""

	def __init__(self, tokens):
		self.tokens = tokens
		self.pos = 0
		self.depth = 0

	def peek(self):
		if self.pos < len(self.tokens):
			return self.tokens[self.pos][0]
		return None

	def parseAll(self, caseSensitive, inGroup=False):
		matchers = []
		while True:
			kind = self.peek()
			if kind is None or (kind == ">" and inGroup):
				break
			if kind == ">":
				self.pos += 1
				continue
			matcher = self.parseAny(caseSensitive)
			if matcher is not None:
				matchers.append(matcher)
		return lambda fields: all(matcher(fields) for matcher in matchers)

	def parseAny(self, caseSensitive):
		options = []
		while True:
			while self.peek() == "|":
				self.pos += 1
			option = self.parseUnary(caseSensitive)
			if option is not None:
				options.append(option)
			if self.peek() != "|":
				break
		if not options:
			return None
		if len(options) == 1:
			return options[0]
		return lambda fields: any(option(fields) for option in options)

	def parseUnary(self, caseSensitive):
		kind = self.peek()
		if kind == "word":
			parts = self.tokens[self.pos][1]
			self.pos += 1
			return _word_matcher(parts, caseSensitive)
		if kind not in ("!", "<", "case"):
			return None
		self.pos += 1
		if self.depth >= FILTER_MAX_NESTING:
			return None
		self.depth += 1
		try:
			if kind == "case":
				return self.parseUnary(True)
			if kind == "!":
				operand = self.parseUnary(caseSensitive)
				if operand is None:
					return None
				return lambda fields: not operand(fields)
			group = self.parseAll(caseSensitive, inGroup=True)
			if self.peek() == ">":
				self.pos += 1
			return group
		finally:
			self.depth -= 1


def help_icon_svg(colour):
	"""A question mark in a circle, drawn in colour. Paths only: wx draws SVG with NanoSVG, which has no text."""
	return (
		'<svg xmlns="http://www.w3.org/2000/svg" width="16" height="16" viewBox="0 0 16 16">'
		'<circle cx="8" cy="8" r="6.9" fill="none" stroke="{colour}" stroke-width="1.4"/>'
		'<path d="M5.9 6.3 A2.1 2.1 0 1 1 8.8 8.25 C8.2 8.55 8 8.95 8 9.6 V10.1" fill="none" '
		'stroke="{colour}" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"/>'
		'<circle cx="8" cy="12.1" r="0.95" fill="{colour}"/>'
		'</svg>'
	).format(colour=colour)


def _help_icon_bundle():
	"""The help icon in the system's button text colour, so it follows high contrast themes. None if wx cannot draw it."""
	try:
		colour = wx.SystemSettings.GetColour(wx.SYS_COLOUR_BTNTEXT).GetAsString(wx.C2S_HTML_SYNTAX)
		bundle = wx.BitmapBundle.FromSVG(help_icon_svg(colour).encode("utf-8"), wx.Size(16, 16))
		return bundle if bundle.IsOk() else None
	except Exception:
		log.debugWarning("Voice Switcher could not draw the filter help icon", exc_info=True)
		return None


def parse_filter(query):
	"""Return a predicate that tells whether any of the given texts match an Everything Search style filter.

	Supported: space (all words), "|" (either side), "!" (not), quoted phrases, "<" ">" grouping,
	"*" and "?" wildcards (the word must then match a whole text) and the "case:" modifier.
	Malformed filters never raise; unclosed quotes and groups end at the end of the filter.
	"""
	matcher = _FilterParser(_filter_tokens(query or "")).parseAll(False)
	return lambda *fields: matcher(fields)


def preset_matches(query, *fields):
	return parse_filter(query)(*fields)


def _serializable_value(value):
	return isinstance(value, (str, int, float, bool)) or value is None


def _get_setting_value(synth, setting_id, default=MISSING_SETTING):
	try:
		return getattr(synth, setting_id)
	except (AttributeError, NotImplementedError):
		return default


def _section_has_key(section, key):
	if hasattr(section, "isSet"):
		try:
			return section.isSet(key)
		except Exception:
			pass
	try:
		return key in section
	except Exception:
		return False


def _snapshot_section_value(section, key):
	if not _section_has_key(section, key):
		return None
	value = section[key]
	# A copy of NVDA's AggregatedSection is not a dict, and NVDA refuses to store it back.
	if hasattr(value, "dict"):
		return value.dict()
	return deepcopy(value)


def _restore_profile_section_value(section, key, snapshot):
	if snapshot is None:
		if _section_has_key(section, key):
			try:
				del section[key]
			except Exception:
				pass
		return
	if not _section_has_key(section, key):
		section[key] = deepcopy(snapshot)
		return
	section[key].clear()
	section[key].update(deepcopy(snapshot))


def _snapshot_profile_values(section, key):
	"""What each active configuration profile stores under key, in NVDA's order. None where a profile stores nothing.

	section is NVDA's aggregated view of a config section. It lists the raw section of every active
	profile in "profiles". Writing to the view changes the most recently activated profile, so only the
	raw sections tell what a failed attempt has to undo.
	"""
	values = []
	for profile_section in section.profiles:
		if profile_section is None or key not in profile_section:
			values.append(None)
			continue
		value = profile_section[key]
		values.append(value.dict() if hasattr(value, "dict") else deepcopy(dict(value)))
	return values


def _restore_profile_values(section, key, values):
	"""Put back what _snapshot_profile_values saw. NVDA's view cannot delete, so this edits the raw sections."""
	for profile_section, value in zip(section.profiles, values):
		if profile_section is None:
			continue
		if value is not None:
			profile_section[key] = deepcopy(value)
		elif key in profile_section:
			del profile_section[key]
	# The view caches what it built from the profiles, and also that a key does not exist.
	section._cache.pop(key, None)


def _preset_synth_candidates(synth_name, settings):
	yield synth_name
	if synth_name == "sapi5" and settings.get("voice"):
		yield LEGACY_SAPI5_FALLBACK_SYNTH


def _preset_voice_is_available(synth, settings):
	voice_id = settings.get("voice")
	if not voice_id:
		return True
	voices = getattr(synth, "availableVoices", {}) or {}
	return not voices or voice_id in voices


def _capture_state(synth):
	state = {}
	for setting in getattr(synth, "supportedSettings", ()):
		setting_id = getattr(setting, "id", None)
		if not setting_id:
			continue
		value = _get_setting_value(synth, setting_id)
		if value is MISSING_SETTING:
			continue
		if _serializable_value(value):
			state[setting_id] = value
	for setting_id in FALLBACK_SETTING_IDS:
		if setting_id in state:
			continue
		value = _get_setting_value(synth, setting_id)
		if value is MISSING_SETTING:
			continue
		if _serializable_value(value):
			state[setting_id] = value
	return state


class PresetStore:
	def __init__(self, path):
		self.path = path
		self.presets = {}

	def load(self):
		try:
			with open(self.path, "r", encoding="utf-8") as stream:
				data = json.load(stream)
		except FileNotFoundError:
			return
		except Exception:
			log.warning("Failed to read voice preset store", exc_info=True)
			self._set_aside_unreadable_file()
			return

		presets = data.get("presets", {}) if isinstance(data, dict) else None
		if not isinstance(presets, dict):
			log.warning("Invalid voice preset store format")
			self._set_aside_unreadable_file()
			return

		valid_presets = {}
		for name, preset in presets.items():
			if not isinstance(name, str) or not isinstance(preset, dict):
				continue
			if not isinstance(preset.get("synth"), str):
				continue
			settings = preset.get("settings", {})
			if not isinstance(settings, dict):
				continue
			valid_presets[name] = {
				"name": name,
				"synth": preset["synth"],
				"settings": settings,
				"voice_name": preset.get("voice_name"),
				"rate": preset.get("rate"),
			}
		self.presets = valid_presets

	def _set_aside_unreadable_file(self):
		# The next save would otherwise replace the only copy of the user's presets.
		kept_path = "%s.unreadable-%s" % (self.path, time.strftime("%Y%m%d-%H%M%S"))
		try:
			os.replace(self.path, kept_path)
		except OSError:
			log.warning("Failed to keep the unreadable voice preset store", exc_info=True)
		else:
			log.warning("Kept the unreadable voice preset store as %s", kept_path)

	def save(self):
		os.makedirs(os.path.dirname(self.path), exist_ok=True)
		payload = {
			"version": 1,
			"presets": self.presets,
		}
		temp_path = f"{self.path}.tmp"
		with open(temp_path, "w", encoding="utf-8") as stream:
			json.dump(payload, stream, ensure_ascii=False, indent=2, sort_keys=True)
		os.replace(temp_path, self.path)

	def add(self, preset):
		self.presets[preset["name"]] = preset

	def delete(self, preset_name):
		if preset_name in self.presets:
			del self.presets[preset_name]

	def get_sorted_items(self):
		return sorted(self.presets.items(), key=lambda item: item[0].casefold())


def save_voice_preset(*, name, synth, settings, voice_name=None, rate=None, replace=False):
	"""Public integration API for another add-on to add one Voice Switcher preset."""
	name = (name or "").strip()
	synth = (synth or "").strip()
	if not name or not synth or not isinstance(settings, dict):
		raise ValueError("name, synth and settings are required")
	store = _active_plugin.store if _active_plugin is not None else PresetStore(PERSISTENCE_FILE)
	if _active_plugin is None:
		store.load()
	if name in store.presets and not replace:
		raise DuplicatePresetNameError(name)
	previous = deepcopy(store.presets.get(name))
	preset = {
		"name": name,
		"synth": synth,
		"settings": deepcopy(settings),
		"voice_name": voice_name,
		"rate": rate,
	}
	store.add(preset)
	try:
		store.save()
	except Exception:
		if previous is None:
			store.delete(name)
		else:
			store.add(previous)
		raise
	return deepcopy(preset)


def capture_current_preset(name):
	synth = _get_synth()
	if synth is None:
		raise RuntimeError(_("No active speech synthesizer."))

	settings = _capture_state(synth)
	voice_id = settings.get("voice", getattr(synth, "voice", None))
	rate = settings.get("rate", getattr(synth, "rate", None))
	voice_name = _voice_display_name(synth, voice_id)
	return {
		"name": name,
		"synth": synth.name,
		"settings": settings,
		"voice_name": voice_name,
		"rate": rate,
	}


def suggest_preset_name(preset):
	voice_name = preset.get("voice_name") or _("Unknown voice")
	return _clean_voice_name(voice_name)


def _base_profile_speech_section():
	"""The speech section of NVDA's base profile. A new NVDA configuration has none until speech settings are saved."""
	base_profile = config.conf.profiles[0]
	if "speech" not in base_profile:
		base_profile["speech"] = {}
	return base_profile["speech"]


def _apply_settings_to_config(synth_name, settings):
	profile_speech_section = _base_profile_speech_section()
	# The base profile has a section for a synth only once settings for it were saved.
	if synth_name not in profile_speech_section:
		profile_speech_section[synth_name] = {}
	profile_section = profile_speech_section[synth_name]
	profile_section.clear()
	profile_section.update(deepcopy(settings))
	config.conf["speech"][synth_name] = deepcopy(settings)
	config_section = config.conf["speech"][synth_name]
	if hasattr(config_section, "_cache"):
		config_section._cache.clear()


def _apply_failure_message(preset, synth_name, voice_missing, synth_failed):
	"""Tell the user why a preset could not be applied, so they know what to reinstall or re-save."""
	if voice_missing:
		voice = preset.get("voice_name") or preset.get("settings", {}).get("voice")
		# Translators: Reported when a preset's voice is no longer installed. {voice} is the voice's name.
		return _("The preset could not be applied: the voice {voice} is not available.").format(voice=voice)
	if synth_failed:
		# Translators: Reported when a preset's synthesizer is missing or fails to start.
		# {synth} is the synthesizer's internal name, for example espeak.
		return _("The preset could not be applied: the synthesizer {synth} could not be loaded.").format(
			synth=synth_name,
		)
	return _("The preset could not be applied.")


def apply_preset(preset):
	synth_name = preset.get("synth")
	settings = preset.get("settings", {})
	if not synth_name or not isinstance(settings, dict):
		ui.message(_("This preset is invalid."))
		return False

	log.info(f"Applying voice preset {preset.get('name', '<unnamed>')!r} for synth {synth_name!r}")
	log.debug(f"Voice preset stored settings: {settings!r}")

	original_synth = _get_synth()
	original_name = original_synth.name if original_synth is not None else None
	# What every active profile, and the base profile, stored for each synth this attempt writes to.
	previous_configs = {}
	previous_profile_configs = {}
	# Why the candidates were rejected, for the message to the user.
	voice_missing = False
	synth_failed = False

	try:
		speech_section = config.conf["speech"]
		profile_speech_section = _base_profile_speech_section()
	except Exception:
		log.warning("Failed to apply voice preset: NVDA's speech configuration is not available", exc_info=True)
		ui.message(_("The preset could not be applied."))
		return False

	def remember(name):
		if name not in previous_configs:
			previous_configs[name] = _snapshot_profile_values(speech_section, name)
			previous_profile_configs[name] = _snapshot_section_value(profile_speech_section, name)

	try:
		if original_name:
			remember(original_name)
		current_synth = None
		for candidate_synth_name in _preset_synth_candidates(synth_name, settings):
			remember(candidate_synth_name)
			target_settings = deepcopy(settings)
			log.debug(
				f"Voice preset target settings written to config for synth {candidate_synth_name!r}: "
				f"{target_settings!r}"
			)
			_apply_settings_to_config(candidate_synth_name, target_settings)

			current_synth = _get_synth()
			try:
				if current_synth is None or current_synth.name != candidate_synth_name:
					if not synthDriverHandler.setSynth(candidate_synth_name):
						log.info("Voice preset synth candidate unavailable: %s", candidate_synth_name)
						synth_failed = True
						current_synth = None
						continue
					current_synth = _get_synth()
					if current_synth is None or current_synth.name != candidate_synth_name:
						log.info("Voice preset synth candidate did not activate: %s", candidate_synth_name)
						synth_failed = True
						current_synth = None
						continue
				else:
					current_synth.loadSettings(onlyChanged=True)
			except Exception:
				log.info("Voice preset synth candidate failed while loading settings: %s", candidate_synth_name, exc_info=True)
				synth_failed = True
				current_synth = None
				continue
			if not _preset_voice_is_available(current_synth, target_settings):
				log.info(
					"Voice preset voice %r not available for synth %r",
					target_settings.get("voice"),
					candidate_synth_name,
				)
				voice_missing = True
				current_synth = None
				continue
			break
		else:
			raise RuntimeError("Could not switch to synthesizer %s" % synth_name)
		if current_synth is None:
			raise RuntimeError("No active synth after applying preset")
		current_synth.saveSettings()
		log.info(
			f"Voice preset {preset.get('name', '<unnamed>')!r} applied successfully; "
			f"active voice={_get_setting_value(current_synth, 'voice', None)!r}"
		)
	except Exception:
		log.warning("Failed to apply voice preset", exc_info=True)
		try:
			for touched_synth_name, values in previous_configs.items():
				_restore_profile_values(speech_section, touched_synth_name, values)
				# The base profile again: if it had no speech section before this attempt, NVDA's view does not list it.
				_restore_profile_section_value(
					profile_speech_section,
					touched_synth_name,
					previous_profile_configs.get(touched_synth_name),
				)
		except Exception:
			log.warning("Failed to restore the speech configuration after a failed voice preset", exc_info=True)
		if original_name is not None:
			rollback_synth = _get_synth()
			if rollback_synth is None or rollback_synth.name != original_name:
				synthDriverHandler.setSynth(original_name)
				rollback_synth = _get_synth()
			if rollback_synth is not None and rollback_synth.name == original_name:
				try:
					if _get_synth() is rollback_synth:
						rollback_synth.loadSettings(onlyChanged=True)
					rollback_synth.saveSettings()
				except Exception:
					log.warning("Failed to persist rolled-back synth state", exc_info=True)
		ui.message(_apply_failure_message(preset, synth_name, voice_missing, synth_failed))
		return False
	return True


class _NamedAccessible(wx.Accessible):
	"""Gives a control a spoken name that differs from its visible label."""

	def __init__(self, window, name):
		super().__init__(window)
		self._name = name

	def GetName(self, childId):
		return (wx.ACC_OK, self._name)


def _filter_help_text():
	return "\n".join((
		_("The filter shows only the presets that match what you type."),
		_("It searches the list row, which holds the preset name, voice and speed, and the synthesizer name."),
		_("Letter case is ignored. The list updates shortly after you stop typing."),
		"",
		_("Supported syntax, a subset of Everything Search:"),
		_("Space: every word must match. Example: zira 50"),
		_("Vertical bar |: either side may match. Example: zira | david"),
		_("Exclamation mark ! before a word: the word must not match. Example: !sapi5"),
		_("Quotes: an exact phrase, spaces included. Example: \"voice: zira\""),
		_("Angle brackets < and >: group words. Example: <zira | david> !32"),
		_("A vertical bar binds more tightly than a space: english zira|david means english, and zira or david."),
		_("Asterisk * matches any number of characters, question mark ? matches exactly one."),
		_("A word with * or ? must match the whole list row or the whole synthesizer name, not just a part of it."),
		_("Examples: dav* finds presets whose name starts with dav. *50% finds presets with speed 50%. sapi5* finds SAPI 5 presets."),
		_("case: before a word or a group makes it case sensitive. Example: case:Zira"),
		_("Inside quotes, | < > ! * and ? are ordinary characters."),
		_("Other Everything Search functions and modifiers are not supported."),
		"",
		_("In the filter field, press Down Arrow to move to the preset list, Enter to load the selected preset and close, and F1 to open this help."),
		_("While the list is filtered, Escape clears the filter. Press Escape again to close the dialog."),
	))


class FilterHelpDialog(wx.Dialog):
	def __init__(self, parent):
		super().__init__(parent, title=_("Filter help"), style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER)
		mainSizer = wx.BoxSizer(wx.VERTICAL)
		sizerHelper = gui.guiHelper.BoxSizerHelper(self, orientation=wx.VERTICAL)
		self.helpText = sizerHelper.addLabeledControl(
			_("Filter &syntax"),
			wx.TextCtrl,
			value=_filter_help_text(),
			style=wx.TE_MULTILINE | wx.TE_READONLY,
			size=(560, 320),
		)
		buttonHelper = gui.guiHelper.ButtonHelper(orientation=wx.HORIZONTAL)
		closeButton = buttonHelper.addButton(self, wx.ID_CLOSE, _("&Close"))
		closeButton.Bind(wx.EVT_BUTTON, lambda event: self.EndModal(wx.ID_CLOSE))
		sizerHelper.addDialogDismissButtons(buttonHelper)
		self.SetEscapeId(wx.ID_CLOSE)
		mainSizer.Add(sizerHelper.sizer, border=gui.guiHelper.BORDER_FOR_DIALOGS, flag=wx.ALL)
		self.SetSizer(mainSizer)
		mainSizer.Fit(self)
		self.helpText.SetInsertionPoint(0)
		self.helpText.SetFocus()
		self.CenterOnScreen()


class PresetManagerDialog(wx.Dialog):
	def __init__(self, parent, store, initiallySelectedPresetName=None, onPresetLoaded=None):
		super().__init__(
			parent,
			title=_("Voice presets"),
			style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER,
		)
		self.store = store
		self._entries = []
		self._initiallySelectedPresetName = initiallySelectedPresetName
		self._onPresetLoaded = onPresetLoaded
		self._filterQuery = ""
		self._filterTimer = None

		mainSizer = wx.BoxSizer(wx.VERTICAL)
		sizerHelper = gui.guiHelper.BoxSizerHelper(self, orientation=wx.VERTICAL)
		filterHelper = gui.guiHelper.LabeledControlHelper(self, _("&Filter"), wx.TextCtrl, size=(360, -1))
		self.filterEdit = filterHelper.control
		# The button shows only an icon, so a screen reader gets a spoken name from _NamedAccessible.
		icon = _help_icon_bundle()
		if icon is not None:
			self.filterHelpButton = wx.BitmapButton(self, bitmap=icon)
		else:
			self.filterHelpButton = wx.Button(self, label=_("?"), style=wx.BU_EXACTFIT)
		self.filterHelpButton.SetToolTip(_("Filter help"))
		self.filterHelpButton.SetAccessible(_NamedAccessible(self.filterHelpButton, _("Filter help")))
		filterHelper.sizer.AddSpacer(gui.guiHelper.SPACE_BETWEEN_ASSOCIATED_CONTROL_HORIZONTAL)
		filterHelper.sizer.Add(self.filterHelpButton, flag=wx.ALIGN_CENTER_VERTICAL)
		sizerHelper.addItem(filterHelper.sizer)
		self.filterEdit.Bind(wx.EVT_TEXT, self.onFilterTextChanged)
		self.filterHelpButton.Bind(wx.EVT_BUTTON, self.onFilterHelp)

		self.listBox = sizerHelper.addLabeledControl(
			_("Saved &presets"),
			wx.ListBox,
			style=wx.LB_SINGLE | wx.LB_HSCROLL,
			size=(560, 240),
		)
		self.listBox.Bind(wx.EVT_LISTBOX_DCLICK, self.onLoad)
		self.listBox.Bind(wx.EVT_LISTBOX, self.onSelectionChanged)

		buttonHelper = gui.guiHelper.ButtonHelper(orientation=wx.HORIZONTAL)
		self.loadButton = buttonHelper.addButton(self, wx.NewIdRef(), _("&Load"))
		self.saveButton = buttonHelper.addButton(self, wx.NewIdRef(), _("&Save current voice..."))
		self.renameButton = buttonHelper.addButton(self, wx.NewIdRef(), _("&Rename"))
		self.deleteButton = buttonHelper.addButton(self, wx.NewIdRef(), _("&Delete"))
		self.closeButton = buttonHelper.addButton(self, wx.ID_CANCEL, _("&Close"))

		sizerHelper.addItem(buttonHelper)

		self.loadButton.Bind(wx.EVT_BUTTON, self.onLoad)
		self.saveButton.Bind(wx.EVT_BUTTON, self.onSaveCurrent)
		self.renameButton.Bind(wx.EVT_BUTTON, self.onRename)
		self.deleteButton.Bind(wx.EVT_BUTTON, self.onDelete)
		self.closeButton.Bind(wx.EVT_BUTTON, self.onClose)
		self.Bind(wx.EVT_CHAR_HOOK, self.onDialogCharHook)

		self.EscapeId = wx.ID_CANCEL
		self.SetAffirmativeId(self.loadButton.Id)
		self.loadButton.SetDefault()
		mainSizer.Add(sizerHelper.sizer, border=gui.guiHelper.BORDER_FOR_DIALOGS, flag=wx.ALL)
		self.SetSizer(mainSizer)
		mainSizer.Fit(self)
		self.refresh_list(select_name=self._initiallySelectedPresetName)
		self.CenterOnScreen()
		self.Bind(wx.EVT_SHOW, self.onShow)

	def refresh_list(self, select_name=None):
		matches = parse_filter(self._filterQuery)
		self.listBox.Clear()
		self._entries = []
		for name, preset in self.store.get_sorted_items():
			text = self.format_entry(name, preset)
			if not matches(text, preset.get("synth") or ""):
				continue
			self._entries.append((name, preset))
			self.listBox.Append(text)

		if not self._entries:
			self._sync_buttons()
			return

		selected_index = 0
		if select_name is not None:
			for index, (name, _preset) in enumerate(self._entries):
				if name == select_name:
					selected_index = index
					break
		self.listBox.SetSelection(selected_index)
		self._sync_buttons()

	def onShow(self, event):
		if event.IsShown():
			wx.CallAfter(self.Raise)
			wx.CallAfter(self.focusPresetList)
		event.Skip()

	def focusPresetList(self):
		if self._entries:
			index = self.listBox.GetSelection()
			if index == wx.NOT_FOUND:
				index = 0
				self.listBox.SetSelection(index)
			self.listBox.SetFocus()
		elif self._filterQuery.strip():
			self.filterEdit.SetFocus()
		else:
			self.saveButton.SetFocus()

	def onFilterTextChanged(self, event):
		# Each keystroke restarts the pause, so the list is rebuilt once the user stops typing.
		if self._filterTimer is None:
			self._filterTimer = wx.CallLater(FILTER_DEBOUNCE_MS, self._applyFilter)
		else:
			self._filterTimer.Start(FILTER_DEBOUNCE_MS)

	def applyPendingFilter(self):
		if self._filterTimer is not None and self._filterTimer.IsRunning():
			self._filterTimer.Stop()
			self._applyFilter()

	def _applyFilter(self):
		if not self:
			# The dialog was destroyed before the pause ended.
			return
		hadEntries = bool(self._entries)
		selected = self._selected_entry()
		self._filterQuery = self.filterEdit.GetValue()
		self.refresh_list(select_name=selected[0] if selected is not None else None)
		if hadEntries and not self._entries:
			ui.message(_("No presets match the filter."))

	def clearFilter(self):
		"""Show every preset again, keeping the selected one selected."""
		if self._filterTimer is not None and self._filterTimer.IsRunning():
			self._filterTimer.Stop()
		selected = self._selected_entry()
		self.filterEdit.ChangeValue("")
		self._filterQuery = ""
		self.refresh_list(select_name=selected[0] if selected is not None else None)
		ui.message(_("Filter cleared"))

	def showPreset(self, name):
		"""Refresh the list with a preset selected, clearing the filter if it would hide that preset."""
		self.applyPendingFilter()
		self.refresh_list(select_name=name)
		if self._filterQuery and all(entryName != name for entryName, _preset in self._entries):
			self.filterEdit.ChangeValue("")
			self._filterQuery = ""
			self.refresh_list(select_name=name)

	def onFilterHelp(self, event):
		dialog = FilterHelpDialog(self)
		try:
			dialog.ShowModal()
		finally:
			dialog.Destroy()

	def format_entry(self, name, preset):
		voice_name = preset.get("voice_name") or _("Unknown voice")
		rate = _format_rate(preset.get("rate"))
		return _("{name} | Voice: {voice} | Speed: {speed}").format(
			name=name,
			voice=voice_name,
			speed=rate,
		)

	def _selected_entry(self):
		index = self.listBox.GetSelection()
		if index == wx.NOT_FOUND or index < 0 or index >= len(self._entries):
			return None
		return self._entries[index]

	def _sync_buttons(self):
		has_selection = self._selected_entry() is not None
		self.loadButton.Enable(has_selection)
		self.renameButton.Enable(has_selection)
		self.deleteButton.Enable(has_selection)

	def onSelectionChanged(self, event):
		self._sync_buttons()
		event.Skip()

	def onDialogCharHook(self, event):
		if (
			event.GetKeyCode() == wx.WXK_ESCAPE
			and not event.HasAnyModifiers()
			and (self.filterEdit.GetValue() or self._filterQuery)
		):
			# While the list is filtered, Escape shows every preset again. Pressed once more, it closes.
			self.clearFilter()
			return
		focus = wx.Window.FindFocus()
		if focus is self.filterEdit and not event.HasAnyModifiers():
			key = event.GetKeyCode()
			if key == wx.WXK_F1:
				self.onFilterHelp(None)
				return
			if key == wx.WXK_DOWN:
				self.applyPendingFilter()
				if self._entries:
					self.focusPresetList()
					return
			elif key in (wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER):
				# Like Enter in the list, but first bring the list up to date with what was typed.
				self.applyPendingFilter()
				self.onLoad(None, closeAfterLoad=True)
				return
			event.Skip()
			return
		# List shortcuts must not override Enter on Save, Rename or Close.
		if focus is not self.listBox or event.HasAnyModifiers():
			event.Skip()
			return
		key = event.GetKeyCode()
		if key in (wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER):
			self.onLoad(None, closeAfterLoad=True)
			return
		if key == wx.WXK_F2:
			self.onRename(None)
			return
		if key == wx.WXK_DELETE:
			self.onDelete(None)
			return
		event.Skip()

	def onLoad(self, event, closeAfterLoad=False):
		selected = self._selected_entry()
		if selected is None:
			log.info("Load requested without a selected preset")
			ui.message(_("Select a preset first."))
			return
		name, preset = selected
		log.info(f"Load requested for preset {name!r}")
		if apply_preset(preset):
			ui.message(_("Loaded preset {name}.").format(name=name))
			if self._onPresetLoaded is not None:
				self._onPresetLoaded(name)
			if closeAfterLoad:
				if self.IsModal():
					self.EndModal(wx.ID_OK)
				else:
					self.Close()

	def onSaveCurrent(self, event):
		try:
			preset = capture_current_preset("")
		except RuntimeError as error:
			ui.message(str(error))
			return

		default_name = suggest_preset_name(preset)
		dialog = wx.TextEntryDialog(
			self,
			_("Enter a name for this preset."),
			_("Save current voice"),
			value=default_name,
		)
		try:
			if dialog.ShowModal() != wx.ID_OK:
				return
			name = dialog.GetValue().strip()
		finally:
			dialog.Destroy()

		if not name:
			return

		replacing_existing = name in self.store.presets
		if replacing_existing and gui.messageBox(
			_("Replace the saved voice settings in preset {name}?").format(name=name),
			_("Replace voice preset"), wx.YES_NO | wx.NO_DEFAULT | wx.ICON_QUESTION, self,
		) != wx.YES:
			return
		previous_preset = deepcopy(self.store.presets.get(name)) if name in self.store.presets else None
		preset["name"] = name
		self.store.add(preset)
		if not self._save_store():
			if previous_preset is None:
				self.store.delete(name)
			else:
				self.store.add(previous_preset)
			return
		self.showPreset(name)
		ui.message(_("Preset updated.") if replacing_existing else _("Preset saved."))

	def onRename(self, event):
		selected = self._selected_entry()
		if selected is None:
			return
		old_name, preset = selected
		dialog = wx.TextEntryDialog(
			self,
			_("Enter a new name for this preset."),
			_("Rename preset"),
			value=old_name,
		)
		try:
			if dialog.ShowModal() != wx.ID_OK:
				return
			new_name = dialog.GetValue().strip()
		finally:
			dialog.Destroy()

		if not new_name or new_name == old_name:
			return

		replaced_preset = deepcopy(self.store.presets.get(new_name)) if new_name in self.store.presets else None
		if replaced_preset is not None and gui.messageBox(
			_("A preset named {name} already exists. Replace it?").format(name=new_name),
			_("Replace preset"),
			wx.YES_NO | wx.NO_DEFAULT | wx.ICON_QUESTION,
			self,
		) != wx.YES:
			return

		original_preset = deepcopy(preset)
		renamed_preset = deepcopy(preset)
		renamed_preset["name"] = new_name
		self.store.delete(old_name)
		self.store.add(renamed_preset)
		if not self._save_store():
			self.store.delete(new_name)
			self.store.add(original_preset)
			if replaced_preset is not None:
				self.store.add(replaced_preset)
			return
		self.showPreset(new_name)
		ui.message(_("Preset renamed."))

	def onDelete(self, event):
		selected = self._selected_entry()
		if selected is None:
			return
		name, _preset = selected
		if (
			gui.messageBox(
				_("Delete preset {name}? This cannot be undone.").format(name=name),
				_("Delete preset"),
				wx.YES_NO | wx.NO_DEFAULT | wx.ICON_QUESTION,
				self,
			)
			!= wx.YES
		):
			return
		previous_preset = deepcopy(self.store.presets.get(name))
		selected_index = self.listBox.GetSelection()
		self.store.delete(name)
		if not self._save_store():
			if previous_preset is not None:
				self.store.add(previous_preset)
			return
		self.refresh_list()
		if self._entries:
			self.listBox.SetSelection(min(selected_index, len(self._entries) - 1))
		self.focusPresetList()
		ui.message(_("Preset deleted."))

	def onClose(self, event):
		if self.IsModal():
			self.EndModal(wx.ID_CANCEL)
		else:
			self.Close()

	def _save_store(self):
		try:
			self.store.save()
		except Exception:
			gui.messageBox(
				_("Could not save presets to disk. Check your NVDA configuration folder permissions."),
				_("Save error"),
				wx.OK | wx.ICON_ERROR,
				self,
			)
			return False
		return True


class GlobalPlugin(BaseGlobalPlugin):
	scriptCategory = _("MaxLogic Voice Switcher")

	def __init__(self, *args, **kwargs):
		global _active_plugin
		super().__init__(*args, **kwargs)
		self.store = PresetStore(PERSISTENCE_FILE)
		self.store.load()
		_active_plugin = self
		self.lastLoadedPresetName = None
		self._dialog = None

	def terminate(self):
		global _active_plugin
		if _active_plugin is self:
			_active_plugin = None
		# The dialog belongs to this plugin instance. Left open, it would keep editing a store nobody reads.
		# Clearing _dialog also cancels a dialog that is queued but not shown yet: see show_dialog.
		dialog, self._dialog = self._dialog, None
		# A destroyed wx window is false.
		if dialog:
			try:
				if dialog.IsModal():
					dialog.EndModal(wx.ID_CANCEL)
			except Exception:
				log.debugWarning("Voice Switcher could not close its dialog", exc_info=True)
		super().terminate()

	@scriptHandler.script(
		description=_("Opens the voice preset manager."),
		gesture="kb:nvda+w",
	)
	def script_showPresetManager(self, gesture):
		# NVDA runs this gesture inside the open dialog too. Return to that dialog instead of stacking another.
		if self._dialog is not None and self._dialog.IsShown():
			focused = wx.Window.FindFocus()
			if focused is None or wx.GetTopLevelParent(focused) is not self._dialog:
				self._dialog.Raise()
				self._dialog.focusPresetList()
			return
		preferred_name = self.lastLoadedPresetName if self.lastLoadedPresetName in self.store.presets else None
		dialog = PresetManagerDialog(
			gui.mainFrame,
			self.store,
			initiallySelectedPresetName=preferred_name,
			onPresetLoaded=self._rememberLoadedPreset,
		)
		if not hasattr(gui, "displayDialogAsModal"):
			gui.runScriptModalDialog(dialog)
			return

		def show_dialog():
			try:
				# The plugin may have been unloaded between the key press and this call.
				if self._dialog is dialog:
					gui.displayDialogAsModal(dialog)
			finally:
				if self._dialog is dialog:
					self._dialog = None
				dialog.Destroy()

		self._dialog = dialog
		wx.CallAfter(show_dialog)

	def _rememberLoadedPreset(self, presetName):
		self.lastLoadedPresetName = presetName
