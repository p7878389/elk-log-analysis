"""Deployment decisions that must work before Compose creates a data volume."""
import importlib.util
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("storage", ROOT / "deploy" / "storage_check.py")
storage = importlib.util.module_from_spec(spec)
spec.loader.exec_module(storage)


class StorageTests(unittest.TestCase):
    def pair(self, project):
        return [(project + "_" + role, project, role) for role in ("elk-data", "elk-repos")]

    def test_fresh_and_existing(self):
        self.assertEqual(storage.choose([], []), "")
        self.assertEqual(storage.choose(self.pair("deploy"), []), "deploy")
        self.assertEqual(storage.choose(self.pair("elk-mcp"), []), "")

    def test_partial_unowned_or_ambiguous(self):
        for volumes in [self.pair("deploy")[:1], self.pair("elk-mcp")[1:],
                        self.pair("a") + self.pair("b"), [("deploy_elk-data", "", "")]]:
            with self.subTest(volumes=volumes), self.assertRaises(ValueError):
                storage.choose(volumes, [])

    def test_mixed_mount(self):
        with self.assertRaises(ValueError):
            storage.choose(self.pair("deploy"), [("deploy", [{"Destination": "/repos", "Type": "bind"}])])


class MigrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        module = importlib.util.spec_from_file_location("migration", ROOT / "deploy" / "docker-migrate.py")
        cls.migration = importlib.util.module_from_spec(module)
        module.loader.exec_module(cls.migration)

    def test_paths_and_sibling_prefix(self):
        overlaps = self.migration.overlapping
        self.assertTrue(overlaps(Path("/srv/elk"), Path("/srv/elk/repos")))
        self.assertFalse(overlaps(Path("/srv/elk"), Path("/srv/elk-old")))

    def test_manifest_detects_contents_and_symlink_target(self):
        from tempfile import TemporaryDirectory
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            entry = root / "record"
            entry.write_text("a")
            link = root / "latest"
            link.symlink_to("record")
            digest = self.migration.manifest(root)
            entry.write_text("b")
            self.assertNotEqual(digest, self.migration.manifest(root))
            digest = self.migration.manifest(root)
            link.unlink()
            link.symlink_to("other")
            self.assertNotEqual(digest, self.migration.manifest(root))
