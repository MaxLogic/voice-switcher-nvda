"""Installing the renamed add-on removes only our own old voiceSwitcher install."""
import importlib.util
import os
from pathlib import Path
import sys
import tempfile
import types
import unittest
from unittest.mock import patch


INSTALL_TASKS_PATH = Path(__file__).resolve().parents[1] / "addon/installTasks.py"


class _Addon(object):
	def __init__(self, name, author, path, pendingRemove=False):
		self.name = name
		self.manifest = {"author": author}
		self.path = path
		self.isPendingRemove = pendingRemove
		self.removeRequested = False

	def requestRemove(self):
		self.removeRequested = True


class InstallTasksTests(unittest.TestCase):
	def setUp(self):
		self.tempDir = tempfile.TemporaryDirectory()
		self.addCleanup(self.tempDir.cleanup)
		self.addons = []
		addonHandler = types.ModuleType("addonHandler")
		addonHandler.getAvailableAddons = lambda: list(self.addons)
		logHandler = types.ModuleType("logHandler")
		logHandler.log = types.SimpleNamespace(info=lambda *a, **k: None, error=lambda *a, **k: None)
		patcher = patch.dict(sys.modules, {"addonHandler": addonHandler, "logHandler": logHandler})
		patcher.start()
		self.addCleanup(patcher.stop)
		spec = importlib.util.spec_from_file_location("installTasks", INSTALL_TASKS_PATH)
		self.module = importlib.util.module_from_spec(spec)
		spec.loader.exec_module(self.module)

	def _folder(self, name):
		path = os.path.join(self.tempDir.name, name)
		os.mkdir(path)
		return path

	def test_removes_old_maxlogic_install(self):
		old = _Addon("voiceSwitcher", "MaxLogic", self._folder("voiceSwitcher"))
		self.addons.append(old)
		self.module.onInstall()
		self.assertTrue(old.removeRequested)

	def test_keeps_other_authors_voice_switcher(self):
		other = _Addon("voiceSwitcher", "Smart Thinh", self._folder("voiceSwitcher"))
		self.addons.append(other)
		self.module.onInstall()
		self.assertFalse(other.removeRequested)

	def test_keeps_development_junction(self):
		dev = _Addon("voiceSwitcher", "MaxLogic", self._folder("voiceSwitcher"))
		self.addons.append(dev)
		with patch.object(self.module, "_isJunctionOrLink", return_value=True):
			self.module.onInstall()
		self.assertFalse(dev.removeRequested)

	def test_ignores_other_addons_and_pending_removals(self):
		unrelated = _Addon("somethingElse", "MaxLogic", self._folder("somethingElse"))
		pending = _Addon("voiceSwitcher", "MaxLogic", self._folder("voiceSwitcher"), pendingRemove=True)
		self.addons.extend([unrelated, pending])
		self.module.onInstall()
		self.assertFalse(unrelated.removeRequested)
		self.assertFalse(pending.removeRequested)

	def test_failure_does_not_abort_install(self):
		def broken():
			raise RuntimeError("state file locked")
		sys.modules["addonHandler"].getAvailableAddons = broken
		self.module.onInstall()


if __name__ == "__main__":
	unittest.main()
