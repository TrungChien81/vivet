"""Offline checks for the daily job. Run with python -m unittest -v."""

import io
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import main
import scraper
import uploader


class ScraperTests(unittest.TestCase):
    def test_removes_ads_but_keeps_article_content(self):
        html = (
            '<div class="advertisement">Sponsored message</div>'
            '<aside class="ad-banner">Buy now</aside>'
            '<h2>Advertising settings</h2><p>Keep these steps.</p>'
        )
        result = scraper.html_to_markdown(html)
        self.assertNotIn("Sponsored message", result)
        self.assertNotIn("Buy now", result)
        self.assertIn("## Advertising settings", result)
        self.assertIn("Keep these steps.", result)

    def test_anchors_keep_word_boundaries_around_inline_tags(self):
        html = (
            '<a href="#step">Go</a><a href="#brand">Brand</a>'
            '<h2 id="step">Use <em>this</em> tool</h2>'
            '<a name="brand"></a><h3>Opti<strong>Signs</strong> setup</h3>'
        )
        result = scraper.html_to_markdown(html)
        self.assertIn("[Go](#use-this-tool)", result)
        self.assertIn("[Brand](#optisigns-setup)", result)


class SyncTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.paths = [Path(folder.name) / f"{i}.md" for i in range(1, 4)]
        for path in self.paths:
            path.write_text("current", encoding="utf-8")
        self.digest = uploader.checksum("current")
        self.old = {"1": {"old": "different"}, "2": {"same": self.digest}}
        self.new = {
            "1": {"new": self.digest, "old": "different"},
            "2": {"same": self.digest},
            "3": {"added": self.digest},
        }
        self.store = self.start_patch("get_store")
        self.store.return_value = "test-store"
        self.versions = self.start_patch("read_versions")
        self.batch = self.start_patch("index_batch")
        self.request = self.start_patch("request")
        self.start_patch("log_indexing")

    def start_patch(self, name):
        replacement = patch.object(uploader, name)
        self.addCleanup(replacement.stop)
        return replacement.start()

    def test_upload_delta_and_remove_only_old_version(self):
        self.versions.side_effect = [self.old, self.new]
        output = io.StringIO()
        with redirect_stdout(output):
            uploader.sync_articles(self.paths, "fake")
        self.assertEqual(self.batch.call_args.args[-1], self.paths[::2])
        self.request.assert_called_once()
        self.assertEqual(self.request.call_args.args[1:],
                         ("DELETE", "/vector_stores/test-store/files/old"))
        self.assertIn("Sync complete: added=1 updated=1 skipped=1", output.getvalue())

    def test_failed_batch_preserves_previous_copy(self):
        self.versions.return_value = self.old
        self.batch.side_effect = RuntimeError("Indexing failed")
        with self.assertRaises(RuntimeError):
            uploader.sync_articles(self.paths, "fake")
        self.request.assert_not_called()

    def test_unconfirmed_replacement_is_not_removed(self):
        self.versions.return_value = self.old
        with self.assertRaisesRegex(RuntimeError, "Missing indexed version"):
            uploader.sync_articles(self.paths, "fake")
        self.request.assert_not_called()

    def test_recover_after_interrupted_cleanup_without_upload(self):
        self.versions.return_value = self.new
        uploader.sync_articles(self.paths, "fake")
        self.batch.assert_not_called()
        self.assertTrue(self.request.call_args.args[-1].endswith("/old"))

    def test_unchanged_files_are_not_uploaded(self):
        self.versions.return_value = {"2": self.old["2"]}
        uploader.sync_articles([self.paths[1]], "fake")
        self.batch.assert_not_called()
        self.request.assert_not_called()

    def test_cross_platform_line_endings(self):
        self.assertEqual(uploader.checksum("a\nb"), uploader.checksum("a\r\nb"))

    def test_incomplete_scrape_stops_upload(self):
        with patch.object(uploader, "api_key", return_value="fake"), \
             patch.object(main.scraper, "main", side_effect=SystemExit(1)), \
             patch.object(uploader, "sync_articles") as sync:
            with self.assertRaises(SystemExit):
                main.main()
            sync.assert_not_called()
