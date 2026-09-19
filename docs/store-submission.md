# Submitting MaxLogic Voice Switcher to the NVDA Add-on Store

The store is fed by [nvaccess/addon-datastore](https://github.com/nvaccess/addon-datastore). You submit an issue form for each release. A bot reads the manifest from the released `.nvda-addon`, records its SHA256, scans it with VirusTotal, and merges a pull request if all checks pass.

## Why the ID changed

The store already has an add-on with the ID `voiceSwitcher`: "Voice Switcher" by Smart Thinh (github.com/smartthinh/voice-switcher). An ID belongs to the people who submitted it first, so 0.2.0 uses the ID `maxlogicVoiceSwitcher` and the name "MaxLogic Voice Switcher". The global plugin module is now `maxlogicVoiceSwitcher.py`, so it cannot clash with the other add-on's module.

`installTasks.py` removes the old `voiceSwitcher` install after the restart, but only when its author is `MaxLogic` and it is not a junction. Presets live in `voice-switcher-presets.json` in the NVDA config folder, so they survive the change.

## 1. Test the package in NVDA

1. Close NVDA.
2. Replace the development junction. It is still named after the old ID:
   ```powershell
   Remove-Item "$env:APPDATA\nvda\addons\voiceSwitcher"   # removes only the junction, not the repo
   New-Item -ItemType Junction -Path "$env:APPDATA\nvda\addons\maxlogicVoiceSwitcher" -Target "F:\projects\MaxLogic\NVDA MaxLogic Plugins\voice-switcher\addon"
   ```
   Or skip the junction and install `dist\maxlogicVoiceSwitcher-0.2.0.nvda-addon` normally, to also test the install task.
3. Start NVDA. Check that NVDA+W opens the dialog, your presets are still listed, and **Input gestures** shows the category "MaxLogic Voice Switcher".
4. Optional: to test the upgrade on a clean NVDA (portable copy), install 0.1.2, save a preset, install 0.2.0 and restart. Only MaxLogic Voice Switcher should remain, with the preset still there.

## 2. Release on GitHub

The work is on branch `review/2026-09`. The release must come from `main`.

```powershell
cd "F:\projects\MaxLogic\NVDA MaxLogic Plugins\voice-switcher"
python -m pytest -q
python build.py
git switch main
git merge --ff-only review/2026-09
git tag v0.2.0
git push origin main v0.2.0
gh release create v0.2.0 dist\maxlogicVoiceSwitcher-0.2.0.nvda-addon --title "MaxLogic Voice Switcher 0.2.0" --notes-file docs\release-notes-0.2.0.md
```

Use the 0.2.0 section of `CHANGELOG.md` as `docs\release-notes-0.2.0.md`. Put the ID change first, because users of 0.1.x need to know about it.

Check that the file downloads without signing in:

```powershell
curl.exe -sIL -o NUL -w "%{http_code}\n" https://github.com/MaxLogic/voice-switcher-nvda/releases/download/v0.2.0/maxlogicVoiceSwitcher-0.2.0.nvda-addon
```

It must print `200`.

## 3. Fill in the form

Open https://github.com/nvaccess/addon-datastore/issues/new/choose and choose **Add-on registration**. Sign in as the GitHub account that owns the `MaxLogic` organisation. The first review checks that the submitter owns the source repository.

| Field | Value |
| --- | --- |
| Download URL | `https://github.com/MaxLogic/voice-switcher-nvda/releases/download/v0.2.0/maxlogicVoiceSwitcher-0.2.0.nvda-addon` |
| Source URL | `https://github.com/MaxLogic/voice-switcher-nvda` |
| Publisher | `MaxLogic` |
| Channel | `stable` |
| License Name | `MIT` |
| License URL | `https://github.com/MaxLogic/voice-switcher-nvda/blob/main/LICENSE` |

The form does not ask for anything else. The bot reads these from `manifest.ini`:

| Manifest key | Value |
| --- | --- |
| `name` (add-on ID) | `maxlogicVoiceSwitcher` |
| `summary` | `MaxLogic Voice Switcher` |
| `version` | `0.2.0` |
| `minimumNVDAVersion` | `2024.1` |
| `lastTestedNVDAVersion` | `2026.2` (a released NVDA version, so `stable` is allowed) |

## 4. After submitting

- The bot comments on the issue. If validation fails, it posts the errors and closes the issue. Fix the manifest or the release, then submit a new form.
- This is the first submission of `maxlogicVoiceSwitcher`, so an NV Access staff member must approve it. That can take up to two weeks. They add you to `submitters.json` for this ID.
- If VirusTotal flags the file, staff review it by hand. This add-on contains no binaries, so a flag is unlikely.
- Once the pull request merges, the add-on shows up in NVDA's Add-on Store within a few hours.

## Later releases

1. Bump `version` and `changelog` in `addon\manifest.ini`, and update `CHANGELOG.md`.
2. Build, tag `vX.Y.Z`, and create the GitHub release with the new package.
3. Submit the same form with the new download URL. After the first approval, later versions merge automatically.

You can't replace a published version. If a release is broken, publish a higher version number. Use the `beta` or `dev` channel for test builds, or when `lastTestedNVDAVersion` is an NVDA beta.

## After it is live

- Announce it on the NVDA add-ons list (https://nvda-addons.groups.io/g/nvda-addons). Say that users of 0.1.x can install from the store, and that the old add-on is removed by itself.
- Add an "Install from the NVDA Add-on Store" line to `README.md` and the user guide.
