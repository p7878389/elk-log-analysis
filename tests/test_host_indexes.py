import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "deploy"))
from host_indexes import mapped_repo


class HostIndexTests(unittest.TestCase):
    def test_only_deployed_repositories(self):
        self.assertEqual(mapped_repo("/srv/repos/team/demo", "/srv/repos", ""), Path("/repos/team/demo"))
        self.assertIsNone(mapped_repo("/srv/repos-other/secret", "/srv/repos", ""))
        self.assertIsNone(mapped_repo("/srv/repos/../secret", "/srv/repos", ""))
        self.assertIsNone(mapped_repo("/srv/data/gitnexus", "", "/srv/data"))
        self.assertEqual(mapped_repo("/srv/data/cache/worktrees/demo", "", "/srv/data"),
                         Path("/data/cache/worktrees/demo"))
