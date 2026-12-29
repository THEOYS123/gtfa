#!/usr/bin/env python3
"""Offline safety/self-test for GTFA. Does not contact GitHub."""
import tempfile
import unittest
import zipfile
from pathlib import Path

import gtfa as app


class FakeClient:
    def __init__(self, tree=None):
        self.tree = tree or []
        self.blobs = []
        self.entries = []
        self.message = ""

    def get_tree(self, owner, repo, branch):
        return "parent-commit", "base-tree", self.tree

    def create_blob(self, owner, repo, raw):
        self.blobs.append(raw)
        return f"blob-{len(self.blobs)}"

    def commit_tree(self, owner, repo, branch, entries, message):
        self.entries = entries
        self.message = message
        return "test-commit"


class GTFASelfTest(unittest.TestCase):
    def test_repo_path_rejects_traversal_and_absolute(self):
        self.assertEqual(app.normalize_repo_path("folder//sub/./file.txt"), "folder/sub/file.txt")
        for value in ("../secret", "/absolute/file", "a/../../b", "\\root\\x"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                app.normalize_repo_path(value)

    def test_folder_layout_options_and_default_ignores(self):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp) / "projek"
            folder.mkdir()
            (folder / "index.html").write_text("hello", encoding="utf-8")
            (folder / ".env").write_text("secret", encoding="utf-8")
            with_name, _, count = app.folder_sources(folder, "", True, app.DEFAULT_IGNORE)
            without_name, _, count2 = app.folder_sources(folder, "web", False, app.DEFAULT_IGNORE)
            self.assertEqual({row[0] for row in with_name}, {"projek/index.html"})
            self.assertEqual({row[0] for row in without_name}, {"web/index.html"})
            self.assertEqual((count, count2), (1, 1))

    def test_zip_layout_and_traversal_protection(self):
        with tempfile.TemporaryDirectory() as temp:
            valid_zip = Path(temp) / "site.zip"
            with zipfile.ZipFile(valid_zip, "w") as archive:
                archive.writestr("site/index.html", "ok")
            sources, _ = app.zip_file_sources(valid_zip, "public", True)
            self.assertEqual([row[0] for row in sources], ["public/site/index.html"])

            unsafe_zip = Path(temp) / "unsafe.zip"
            with zipfile.ZipFile(unsafe_zip, "w") as archive:
                archive.writestr("../outside.txt", "blocked")
            with self.assertRaises(ValueError):
                app.zip_file_sources(unsafe_zip, "", False)

    def test_batch_upload_uses_one_commit(self):
        fake = FakeClient()
        app.commit_upload_entries(
            fake, "owner", "repo", "main",
            [("a.txt", b"one", False), ("folder/b.txt", b"two", False)],
            "offline test", "self-test",
        )
        self.assertEqual(len(fake.blobs), 2)
        self.assertEqual(len(fake.entries), 2)
        self.assertEqual(fake.message, "offline test")

    def test_conflicting_local_file_paths_are_rejected(self):
        fake = FakeClient()
        with self.assertRaises(ValueError):
            app.commit_upload_entries(
                fake, "owner", "repo", "main",
                [("same", b"file", False), ("same/child", b"child", False)],
                "invalid tree", "self-test",
            )
        self.assertEqual(fake.blobs, [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
