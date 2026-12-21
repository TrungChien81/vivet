import os
import re
from html import unescape
from pathlib import Path
from urllib.parse import unquote, urljoin

import requests
from bs4 import BeautifulSoup
from markdownify import markdownify
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

BASE_URL = "https://support.optisigns.com/api/v2/help_center/en-us/articles"
URL = f"{BASE_URL}.json?page[size]=100"
YOUTUBE_ID = 360051014713
GUIDE_URL = f"{BASE_URL}/{YOUTUBE_ID}.json"
OUTPUT_DIR = Path("articles")
MIN_ARTICLES = 30
HEADINGS = ["h1", "h2", "h3", "h4", "h5", "h6"]


def get_json(session: requests.Session, url: str) -> dict:
    """Fetch a Zendesk response or raise an HTTP or decoding error."""
    response = session.get(url, timeout=30)
    response.raise_for_status()
    return response.json()


def fetch_articles(session: requests.Session, url: str) -> tuple[list, str | None]:
    """Return one batch of articles and the URL of the next batch."""
    data = get_json(session, url)
    if url == GUIDE_URL:
        guide = data["article"]
        if guide["id"] != YOUTUBE_ID:
            raise ValueError("Unexpected YouTube article ID")
        return [guide], URL

    if not data["meta"]["has_more"]:
        return data["articles"], None
    next_url = data["links"]["next"]
    if not next_url:
        raise ValueError("Zendesk did not provide the next page")
    return data["articles"], next_url


def normalize_links(soup: BeautifulSoup, article_url: str) -> None:
    """Map Zendesk anchors to Markdown headings and resolve relative URLs."""
    anchor_map = {}
    for target in soup.find_all(["a", *HEADINGS]):
        if not (target.get("name") or target.get("id")):
            continue
        heading = target
        if target.name == "a":
            heading = target.find_parent(HEADINGS) or target.find_next(HEADINGS)
        if heading:
            slug = heading.get_text().strip().lower()
            slug = re.sub(r"[^\w\s-]", "", slug)
            for key in ("name", "id"):
                if target.get(key):
                    anchor_map[target[key]] = re.sub(r"\s+", "-", slug)

    for link in soup.select("a[href]"):
        href = link["href"].strip()
        if href.startswith("#"):
            # Some Zendesk fragments contain double-encoded ampersands.
            name = unescape(unquote(href[1:]))
            if name in anchor_map:
                link["href"] = "#" + anchor_map[name]
        else:
            link["href"] = urljoin(article_url, href)

    for media in soup.select("img[src], video[src], source[src]"):
        media["src"] = urljoin(article_url, media["src"].strip())
    for video in soup.select("video[poster]"):
        video["poster"] = urljoin(article_url, video["poster"].strip())


def html_to_markdown(html_content: str, article_url: str = "") -> str:
    """Clean article HTML and convert it to Markdown with ATX headings."""
    soup = BeautifulSoup(html_content, "html.parser")
    for element in soup.select(
        "script, style, template, .advertisement, .ad-banner"
    ):
        element.decompose()

    for nav in soup.select("nav, [role=navigation]"):
        # Keep in-article tables of contents.
        if not nav.select_one('a[href^="#"]'):
            nav.decompose()

    normalize_links(soup, article_url)
    # Markdownify checks the immediate parent, even inside nested table cells.
    image_parents = {img.parent.name for img in soup.find_all("img")}
    return markdownify(
        str(soup),
        heading_style="ATX",
        keep_inline_images_in=image_parents,
    )


def save_article(article: dict) -> Path | None:
    """Save one UTF-8 file, returning None if cleaning left no content."""
    article_id = article["id"]
    body = article.get("body") or ""
    markdown_content = html_to_markdown(body, article["html_url"])
    if not markdown_content.strip():
        return None

    content = f"""# {article['title']}

Article ID: {article_id}
Article URL: {article['html_url']}
Updated At: {article['updated_at']}

---

{markdown_content}
"""

    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    file_path = OUTPUT_DIR / f"{article_id}.md"
    file_path.write_text(content, encoding="utf-8")
    return file_path


def main(limit: int | None = None) -> list[Path]:
    """Follow every page unless an explicit sample size is requested."""
    if limit is None:
        configured_limit = os.getenv("ARTICLE_LIMIT", "").strip()
        limit = int(configured_limit) if configured_limit else None
    if limit is not None and limit < MIN_ARTICLES:
        raise ValueError(f"Use at least {MIN_ARTICLES} articles.")

    retries = Retry(
        total=3,
        backoff_factor=1,
        status_forcelist=(408, 429, 500, 502, 503, 504),
        respect_retry_after_header=True,
    )
    paths = []
    saved_ids = set()
    visited = set()
    fetched = skipped = failed = 0
    # Only a limited sample might stop before it reaches the guide.
    url = GUIDE_URL if limit is not None else URL

    with requests.Session() as session:
        session.mount("https://", HTTPAdapter(max_retries=retries))
        while url and (limit is None or len(saved_ids) < limit):
            if url in visited:
                print("Repeated Zendesk page URL")
                failed += 1
                break
            visited.add(url)
            try:
                articles, url = fetch_articles(session, url)
            except (requests.RequestException, KeyError, ValueError) as error:
                print(f"Fetch failed: {error}")
                failed += 1
                break

            for article in articles:
                fetched += 1
                article_id = article.get("id")
                if (
                    not isinstance(article_id, int)
                    or article_id in saved_ids
                    or article.get("locale") != "en-us"
                    or article.get("draft")
                    or not article.get("title")
                    or not article.get("html_url")
                    or not article.get("updated_at")
                ):
                    skipped += 1
                    continue

                try:
                    path = save_article(article)
                except (OSError, ValueError) as error:
                    failed += 1
                    print(f"Article {article_id}: {error}")
                    continue
                if path is None:
                    skipped += 1
                    continue

                paths.append(path)
                saved_ids.add(article_id)
                if len(saved_ids) == limit:
                    break

    youtube = YOUTUBE_ID in saved_ids
    print(
        f"Fetched: {fetched} | Saved: {len(saved_ids)} | "
        f"Skipped: {skipped} | Failed: {failed} | YouTube: {youtube}"
    )
    if failed or len(saved_ids) < (limit or MIN_ARTICLES) or not youtube:
        raise SystemExit("Incomplete collection: check failures, count and YouTube guide.")
    return paths


if __name__ == "__main__":
    main()
