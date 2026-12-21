"""Offline checks for the daily job. Run with python -m unittest -v."""

import io
import os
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


class PaginationTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.enterContext(patch.object(scraper, "OUTPUT_DIR", Path(folder.name)))
        self.enterContext(patch.dict(os.environ, ARTICLE_LIMIT=""))
        self.fetch = self.enterContext(patch.object(scraper, "get_json"))
        self.guide = dict(id=scraper.YOUTUBE_ID, title="Guide", body="Hello",
                          locale="en-us", updated_at="today", html_url="https://example.org")
        self.articles = [dict(self.guide, id=i) for i in range(35)]

    def page(self, items, next_url=None):
        return {"articles": items, "meta": {"has_more": bool(next_url)},
                "links": {"next": next_url}}

    def test_every_page_including_guide_on_last_page(self):
        self.fetch.side_effect = [
            self.page(self.articles, "second"),
            self.page([self.articles[0], dict(self.guide, id=36, body=""), self.guide]),
        ]
        paths = scraper.main()
        self.assertEqual(len(set(paths)), 36)
        self.assertEqual(paths[-1].stem, str(scraper.YOUTUBE_ID))

    def test_source_can_grow_past_four_hundred(self):
        pages = [self.page([dict(self.guide, id=i) for i in range(n, n + 100)],
                           str(n + 100)) for n in range(0, 400, 100)]
        self.fetch.side_effect = [*pages, self.page([self.guide])]
        self.assertEqual(len(scraper.main()), 401)

    def test_optional_sample_stops_after_requested_count(self):
        os.environ["ARTICLE_LIMIT"] = "30"
        self.fetch.side_effect = [{"article": self.guide}, self.page(self.articles, "next")]
        paths = scraper.main()
        self.assertEqual(len(paths), 30)
        self.assertEqual(paths[0].stem, str(scraper.YOUTUBE_ID))

    def test_loop_after_minimum_is_still_a_failure(self):
        self.fetch.return_value = self.page([self.guide, *self.articles], scraper.URL)
        with self.assertRaises(SystemExit):
            scraper.main()

    def test_missing_next_page_is_not_success(self):
        page = self.page([self.guide, *self.articles])
        page["meta"]["has_more"] = True
        self.fetch.return_value = page
        with self.assertRaises(SystemExit):
            scraper.main()


class IndexingTests(unittest.TestCase):
    @patch("uploader.time.sleep")
    @patch("uploader.request")
    def test_wait_for_previous_upload_to_finish(self, request, sleep):
        request.side_effect = [
            {"file_counts": {"in_progress": 1, "completed": 30}},
            {"file_counts": {"in_progress": 0, "completed": 31, "total": 31}},
        ]
        uploader.wait_for_indexing(None, "store")
        sleep.assert_called_once()

    @patch("uploader.wait_for_indexing", return_value=2)
    def test_incomplete_listing_blocks_duplicate_upload(self, wait):
        with patch.object(uploader, "list_items", return_value=[{"id": "only"}]):
            with self.assertRaisesRegex(RuntimeError, "Incomplete vector store"):
                uploader.read_versions(None, "store", {})

    @patch("uploader.wait_for_indexing", return_value=1)
    def test_in_progress_file_without_attributes_blocks_duplicate_upload(self, wait):
        files = [{"id": "file", "status": "in_progress", "attributes": {}}]
        with patch.object(uploader, "list_items", return_value=files):
            with self.assertRaisesRegex(RuntimeError, "Still indexing"):
                uploader.read_versions(None, "store", {})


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

    def test_resume_after_second_batch_fails(self):
        self.versions.side_effect = [{}, {"2": self.new["2"], "1": {"new": self.digest}},
                                     self.new]
        self.batch.side_effect = [None, RuntimeError("Interrupted"), None]
        with patch.object(uploader, "BATCH_SIZE", 2):
            with self.assertRaisesRegex(RuntimeError, "Interrupted"):
                uploader.sync_articles(self.paths, "fake")
            self.request.assert_not_called()
            uploader.sync_articles(self.paths, "fake")
        groups = [call.args[-1] for call in self.batch.call_args_list]
        self.assertEqual(groups, [self.paths[:2], self.paths[2:], self.paths[2:]])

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
