**New add-on ID.** Voice Switcher is now called MaxLogic Voice Switcher, with the ID `maxlogicVoiceSwitcher`. Another add-on in the NVDA Add-on Store already uses the old ID, `voiceSwitcher`. If you have 0.1.x installed, installing 0.2.0 removes the old version when NVDA restarts. Your saved presets are kept. An add-on called Voice Switcher by another author is not touched.

Changes:

- The preset dialog has a Filter field (Alt+F) above the list. It narrows the list as you type, using a subset of the Everything Search syntax. The ? button next to it, or F1 in the field, explains the syntax.
- While the list is filtered, Escape clears the filter instead of closing the dialog.
- Loading a preset for a synth whose settings NVDA has never saved works again. Before, it failed with "The preset could not be applied", for example when you switched from XTTS back to a SAPI 5 voice.
- If the presets file cannot be read, it is kept under a new name instead of being overwritten by the next save.
- Pressing NVDA+W while the preset dialog is open no longer opens a second one.
- When a preset cannot be applied, NVDA says why: its voice is not available, or its synthesizer could not be loaded.
- Loading a preset works on an NVDA configuration that has never saved speech settings.

Requires NVDA 2024.1 or later. Tested with NVDA 2026.3.
