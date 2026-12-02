import os
import pathlib
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "scripts"))
import gitlab_sources as sources


class SourceTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.enter = patch.dict(os.environ, {"ELK_CODE_CACHE": tmp.name, "ELK_CODE_ROOT": tmp.name})
        self.enter.start()
        self.addCleanup(self.enter.stop)

    def test_isolated_sources_and_credentials(self):
        first = sources.save({"name":"一组","url":"https://one.example","groups":"a/b","token":"secret-a"})
        second = sources.save({"name":"二组","url":"https://two.example","groups":"a/b","token":"secret-b"})
        self.assertNotEqual(first["id"], second["id"])
        self.assertNotIn("secret", str(sources.listing()))
        edited = dict(first, name="新名称", token="")
        sources.save(edited)
        self.assertEqual(sources.config(first["id"])["auth"]["token"], "secret-a")
        with self.assertRaises(ValueError):
            sources.save(dict(edited, url="https://different.example"))
        self.assertNotEqual(sources.config(first["id"])["dir"], sources.config(second["id"])["dir"])

    def test_removing_one_source_does_not_change_another(self):
        data = {"name":"GitLab","url":"https://gitlab.example","groups":"one","token":"foo"}
        a = sources.save(data)
        b = sources.save(dict(data, groups="two", token="bar"))
        sources.remove(a["id"])
        self.assertEqual([s["id"] for s in sources.listing()], [b["id"]])
        self.assertEqual(sources.config(b["id"])["auth"]["token"], "bar")
