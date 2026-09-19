import os

from logHandler import log


# Before 0.2.0 this add-on used the ID voiceSwitcher, which another author's add-on holds in the NVDA Add-on Store.
LEGACY_ADDON_NAME = "voiceSwitcher"
LEGACY_AUTHOR = "MaxLogic"


def _isJunctionOrLink(path):
	isJunction = getattr(os.path, "isjunction", None)
	return os.path.islink(path) or bool(isJunction and isJunction(path))


def _removeLegacyAddon():
	"""Remove our old voiceSwitcher install so NVDA+W is not bound twice. Presets live in the NVDA config folder and stay."""
	import addonHandler

	for addon in addonHandler.getAvailableAddons():
		if addon.name != LEGACY_ADDON_NAME or addon.isPendingRemove:
			continue
		if addon.manifest.get("author") != LEGACY_AUTHOR:
			log.info("Voice Switcher: leaving %s by %s installed", addon.name, addon.manifest.get("author"))
			continue
		if _isJunctionOrLink(addon.path):
			log.info("Voice Switcher: leaving development install %s in place", addon.path)
			continue
		log.info("Voice Switcher: removing the old %s add-on", addon.name)
		addon.requestRemove()


def onInstall():
	log.info("Installing MaxLogic Voice Switcher")
	try:
		_removeLegacyAddon()
	except Exception:
		log.error("Voice Switcher: could not remove the old voiceSwitcher add-on", exc_info=True)
