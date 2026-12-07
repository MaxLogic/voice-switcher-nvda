# Changelog

## 0.2.0

- The add-on ID is now `maxlogicVoiceSwitcher` and its name is MaxLogic Voice Switcher, because another add-on in the NVDA Add-on Store already uses `voiceSwitcher`. Installing 0.2.0 removes the old MaxLogic `voiceSwitcher` add-on after the NVDA restart. Saved presets are kept. A `voiceSwitcher` add-on by another author is left alone.
- While the preset list is filtered, Escape clears the filter instead of closing the dialog. The filter help button shows a question mark icon, drawn in the system text colour so it follows high contrast themes.
- The preset dialog has a Filter field (Alt+F) above the list that narrows it as you type, using a subset of the Everything Search syntax. The ? button next to it, or F1 in the field, explains the syntax.
- Loading a preset for a synth whose settings NVDA has never saved works again. It failed with "The preset could not be applied", for example when switching from XTTS back to a SAPI 5 voice, and the rollback after such a failure failed too.
- If the presets file cannot be read, it is kept next to the original with `.unreadable-` and the date in its name, instead of being overwritten by the next save.
- Pressing NVDA+W while the preset dialog is open never opens a second one. If focus is elsewhere, the dialog comes to the front with the preset list focused; if focus is already in the dialog, it stays where it is.
- The Save current voice dialog now has the same name as its button.
- When a preset cannot be applied, NVDA says why: "the voice ... is not available" or "the synthesizer ... could not be loaded". Before, it only said that the preset could not be applied.
- Loading a preset works on an NVDA configuration that has never saved speech settings. Before, the command failed without a message.
- Reloading NVDA's plugins closes an open preset dialog, so it cannot keep editing presets that the reloaded add-on no longer reads.
- A preset that cannot be applied no longer leaves its settings behind in a configuration profile. Before, this happened when a profile other than the normal configuration was active.

## 0.1.2

- Respect focused-button keyboard actions and confirm preset replacement for NVDA 2026.2.

## 0.1.1

- Tested with NVDA 2026.1 and updated add-on compatibility metadata.
- Added a legacy SAPI 5 preset fallback to try `sapi5_32` when a stored `sapi5` voice is not available in the 64-bit SAPI 5 driver.

## 0.1.0

- Initial public release of Voice Switcher for NVDA.
- Save, load, rename, and delete speech voice presets from a simple dialog.
- Designed for blind and low-vision NVDA users.
