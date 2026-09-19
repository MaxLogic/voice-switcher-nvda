# MaxLogic Voice Switcher

Voice Switcher is an NVDA add-on that helps you save and reload speech voice presets from a simple dialog. It is designed to be easy to use with a screen reader and to make it quicker to return to a preferred voice setup.

## What It Does

- Saves your current voice settings as a preset.
- Lets you load a saved preset whenever you need it.
- Helps you keep several voice setups available for different tasks.
- Stores your presets in your NVDA user configuration, so they are available again after restart.

## How To Install

1. Download the packaged `.nvda-addon` file.
2. In Windows Explorer, locate the add-on file and press `Enter`, or open NVDA and choose the option to install an add-on from a file.
3. Confirm the installation when NVDA asks.
4. Restart NVDA if prompted.

After installation, the add-on will be available the next time NVDA starts.

Version 0.2.0 changed the add-on ID from `voiceSwitcher` to `maxlogicVoiceSwitcher`, because another add-on in the NVDA Add-on Store already uses the old ID. Installing 0.2.0 or later removes the old MaxLogic Voice Switcher after the restart. Your presets are kept.

## How To Use

1. Press `NVDA+W` to open the Voice Switcher dialog.
2. Select **Save current voice...** to store the voice you are currently using.
3. Type a name for the preset and confirm.
4. To use a preset later, open the dialog again, select the preset you want, and press `Enter` or choose **Load**.

Pressing `NVDA+W` while the dialog is open does not open a second one. If focus is in another window, the dialog comes to the front with the preset list focused. If focus is already in the dialog, it stays where it is.

Keyboard shortcuts while the preset list has focus:

- Press `Enter` or double-click a preset to load it.
- Press `F2` to rename the selected preset.
- Press `Delete` to remove the selected preset.
- Press `Esc` or choose **Close** to close the dialog. While the list is filtered, the first `Esc` clears the filter instead.

Use `Tab` and `Shift+Tab` to move to buttons. `Enter` activates the focused button. An empty manager starts on **Save current voice...**. Saving over an existing preset asks for confirmation.

Button access keys:

- `Alt+S` saves the current setting.
- `Alt+L` loads the selected preset.
- `Alt+R` renames the selected preset.
- `Alt+D` deletes the selected preset.
- `Alt+C` closes the dialog.
- `Alt+F` moves to the filter field.

## Filtering Presets

The **Filter** field above the preset list narrows the list as you type. The list updates shortly after you stop typing. The filter searches the list row (preset name, voice and speed) and the synthesizer name, and ignores letter case. It supports a subset of the Everything Search syntax:

- Space: every word must match. `zira 50`
- `|`: either side may match. `zira | david`
- `!` before a word: the word must not match. `!sapi5`
- Quotes: an exact phrase, spaces included. `"voice: zira"`
- `<` and `>`: group words. `<zira | david> !32`
- `|` binds more tightly than a space, so `english zira|david` means english, and zira or david.
- `*` matches any number of characters and `?` exactly one. A word with `*` or `?` must match the whole list row or the whole synthesizer name. `dav*` finds presets whose name starts with dav, `sapi5*` finds SAPI 5 presets.
- `case:` before a word or group makes it case sensitive. `case:Zira`

Inside quotes, `|`, `<`, `>`, `!`, `*` and `?` are ordinary characters. Other Everything Search functions and modifiers are not supported.

In the filter field, press `Down Arrow` to move to the preset list, `Enter` to load the selected preset and close the dialog, and `F1` for help on the syntax. The help button next to the field, shown as a question mark icon, opens the same help. While the list is filtered, `Escape` clears the filter; press it again to close the dialog.

## Tips

- If you regularly switch between voices, give each preset a clear name that will be easy to recognize later.
- The add-on remembers your presets between NVDA sessions.
- If you change your mind while saving, renaming, or deleting, you can cancel the dialog before confirming.
- A preset loads even for a synthesizer whose settings NVDA has never saved, for example when you switch from XTTS back to a SAPI 5 voice.
- Presets are stored in `voice-switcher-presets.json` in your NVDA user configuration folder. If that file cannot be read, Voice Switcher renames it to `voice-switcher-presets.json.unreadable-` followed by the date and time, and starts with an empty list. Your old presets stay in the renamed file, so a later save does not overwrite them.

## Accessibility

Voice Switcher is intended for blind and low-vision NVDA users. The dialog is keyboard-friendly and works with standard NVDA navigation and speech feedback.

## Compatibility

This release targets NVDA `2026.2`, with a minimum version of `2024.1`.

## Project

Source code and releases: https://github.com/MaxLogic/voice-switcher-nvda
