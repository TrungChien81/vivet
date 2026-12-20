"""Run one scrape and synchronize only the files produced by this run."""

import os
from datetime import datetime, timezone

import requests

import scraper
import uploader


def main():
    """Run once. Fail before uploading if the scrape was incomplete."""
    print(f"Started: {datetime.now(timezone.utc).isoformat()}")
    key = uploader.api_key()
    limit = int(os.getenv("ARTICLE_LIMIT", scraper.DEFAULT_LIMIT))
    if limit < scraper.DEFAULT_LIMIT:
        raise ValueError("Daily sync requires at least 30 articles.")
    paths = scraper.main(limit)
    uploader.sync_articles(paths, key)


if __name__ == "__main__":
    try:
        main()
    except (requests.RequestException, RuntimeError, OSError, KeyError, ValueError) as error:
        raise SystemExit(f"Sync failed: {error}") from None
