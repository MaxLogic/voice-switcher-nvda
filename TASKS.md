# Tasks

## From the September 2026 review

- Loading a preset switches synthesizers on NVDA's main thread, so NVDA is unresponsive until the new synthesizer has started. The MaxLogic XTTS v2 and Kokoro drivers now start their helper in the background; other synthesizers can still be slow to start.
- Loading a preset writes its settings to the base configuration even when a configuration profile is active. Decide whether presets should follow the active profile.
