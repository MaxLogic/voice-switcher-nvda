# Tasks

## From the September 2026 review

- Loading a preset switches synthesizers on NVDA's main thread, so NVDA is unresponsive until the new synthesizer has started. For helper-based synthesizers such as MaxLogic XTTS v2 this can take tens of seconds. NVDA's `setSynth` must run on the main thread, so the fix belongs in the synthesizer: start the helper after `__init__` returns.
- Loading a preset writes its settings to the base configuration even when a configuration profile is active. Decide whether presets should follow the active profile.
