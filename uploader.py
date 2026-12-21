"""Synchronize Markdown articles with the OpenAI vector store."""

import hashlib
import os
import re
import time
from pathlib import Path

import requests
from dotenv import dotenv_values

from scraper import MIN_ARTICLES, YOUTUBE_ID

ROOT = Path(__file__).resolve().parent
API = "https://api.openai.com/v1"
STORE_NAME = "vivet-knowledge-base"
BATCH_SIZE = 25


def request(session, method, path, **kwargs):
    """Send an API request without printing credentials or request headers."""
    response = session.request(method, API + path, timeout=45, **kwargs)
    if not response.ok:
        error = response.json().get("error", {})
        code = error.get("code") or error.get("type")
        message = f"{method} {path}: HTTP {response.status_code} ({code})"
        if code == "rate_limit_exceeded":
            delay = response.headers.get("Retry-After", "")
            match = re.search(r"try again in ([0-9.hms]+[hms])", error.get("message") or "", re.I)
            if delay.isdigit():
                message += f". Retry after {delay} seconds."
            elif match:
                message += f". Retry after {match.group(1)}."
            else:
                message += ". Check your OpenAI project limits before retrying."
        raise RuntimeError(message)
    return response.json()


def list_items(session, path):
    """Read all pages of an OpenAI list endpoint."""
    items = []
    params = {"limit": 100, "order": "asc"}
    while True:
        page = request(session, "GET", path, params=params)
        items.extend(page["data"])
        if not page["has_more"]:
            return items
        params["after"] = page["last_id"]


def get_store(session):
    """Reuse the named store so another run does not create a duplicate."""
    for store in list_items(session, "/vector_stores"):
        if store["name"] == STORE_NAME:
            return store["id"]
    store = request(session, "POST", "/vector_stores", json={"name": STORE_NAME})
    return store["id"]


def index_batch(session, store_id, paths):
    """Upload local files, then ask OpenAI to index the batch."""
    files = []
    for path in paths:
        with path.open("rb") as source:
            uploaded = request(
                session, "POST", "/files", data={"purpose": "assistants"},
                files={"file": (path.name, source, "text/markdown")},
            )
        files.append({
            "file_id": uploaded["id"],
            "attributes": {
                "article_id": path.stem,
                "sha256": checksum(path.read_text(encoding="utf-8")),
            },
        })

    endpoint = f"/vector_stores/{store_id}/file_batches"
    request(session, "POST", endpoint, json={"files": files})


def wait_for_indexing(session, store_id):
    """Wait for this store, including work submitted by an interrupted run."""
    deadline = time.monotonic() + 1800
    last_count = None
    while True:
        store = request(session, "GET", f"/vector_stores/{store_id}")
        counts = store["file_counts"]
        remaining = counts["in_progress"]
        if not remaining:
            return counts["total"]
        if remaining != last_count:
            print(f"Indexing: {remaining} pending, {counts['completed']} ready", flush=True)
            last_count = remaining
        if time.monotonic() >= deadline:
            raise RuntimeError("Indexing still in progress. Retry after it finishes.")
        time.sleep(20)


def count_searchable_chunks(session, store_id, article_id):
    """Count distinct chunks observed via search, not a provider embedding total."""
    result = request(
        session, "POST", f"/vector_stores/{store_id}/search",
        json={
            "query": "OptiSigns",
            "filters": {"type": "eq", "key": "article_id", "value": article_id},
            "max_num_results": 50,
            "ranking_options": {"ranker": "none", "score_threshold": 0},
        },
    )
    hits = result["data"]
    texts = {part["text"] for hit in hits for part in hit["content"]
             if part["type"] == "text" and part["text"].strip()}
    if not texts or len(hits) >= 50 or result.get("has_more"):
        print(f"Warning: incomplete chunk count for {article_id}", flush=True)
    return len(texts)


def log_indexing(session, store_id, article_ids, existing, audit=False):
    """Log new work separately from an optional check of existing articles."""
    added = article_ids - existing
    skipped = len(article_ids) - len(added)
    print(f"Verified files: {len(article_ids)} | Newly indexed: {len(added)} "
          f"| Skipped: {skipped}", flush=True)

    # Search returns relevant chunks only. Distinct texts give a lower bound.
    new_chunks = total = 0
    targets = article_ids if audit else added
    for article_id in sorted(targets):
        try:
            count = count_searchable_chunks(session, store_id, article_id)
        except (requests.RequestException, RuntimeError, KeyError) as error:
            print(f"Chunk verification incomplete for {article_id}: {error}")
            return
        if article_id in added:
            new_chunks += count
        total += count

    print(f"Newly indexed chunks observed (lower bound): {new_chunks}")
    if audit:
        print(f"Searchable chunks observed across {len(targets)} files "
              f"(lower bound): {total}")


def api_key() -> str:
    """Read the Docker/CI secret or fall back to the local development file."""
    key = (os.getenv("OPENAI_API_KEY") or os.getenv("API_KEY")
           or dotenv_values(ROOT / ".env").get("OPENAI_API_KEY"))
    if not key:
        raise ValueError("Missing OPENAI_API_KEY or API_KEY")
    return key


def checksum(text: str) -> str:
    """Ignore Windows versus Linux line endings when comparing Markdown."""
    return hashlib.sha256(text.replace("\r\n", "\n").encode("utf-8")).hexdigest()


def read_versions(session, store_id, wanted):
    """Verify the listing before deciding which articles need uploads."""
    endpoint = f"/vector_stores/{store_id}/files"
    expected = wait_for_indexing(session, store_id)
    items = list_items(session, endpoint)
    if len({item["id"] for item in items}) != expected:
        raise RuntimeError("Incomplete vector store listing. Retry later.")
    versions = {}
    for item in items:
        # OpenAI may not populate attributes until indexing completes.
        if item["status"] == "in_progress":
            raise RuntimeError("Still indexing. Retry later.")
        attrs = item.get("attributes") or {}
        article_id = attrs.get("article_id")
        if article_id not in wanted:
            continue
        if item["status"] != "completed":
            continue

        # Phase 2 attached files with only article_id. Hash the actual stored
        # content, never assume today's local copy matches the older version.
        file_url = f"{endpoint}/{item['id']}"
        if not attrs.get("sha256"):
            content = request(session, "GET", file_url + "/content")
            if content.get("has_more") or len(content["data"]) != 1:
                raise RuntimeError(f"Cannot verify legacy article {article_id}")
            attrs["sha256"] = checksum(content["data"][0]["text"])
            request(session, "POST", file_url, json={"attributes": attrs})
        versions.setdefault(article_id, {})[item["id"]] = attrs["sha256"]
    return versions


def sync_articles(paths, key, audit=False):
    """Upload changes first. Detach older versions only after verification."""
    hashes = {p.stem: checksum(p.read_text(encoding="utf-8")) for p in paths}
    with requests.Session() as session:
        session.headers["Authorization"] = f"Bearer {key}"
        store_id = get_store(session)
        endpoint = f"/vector_stores/{store_id}/files"
        versions = read_versions(session, store_id, hashes)
        pending = [
            p for p in paths
            if hashes[p.stem] not in versions.get(p.stem, {}).values()
        ]
        added = sum(p.stem not in versions for p in pending)
        updated = len(pending) - added
        skipped = len(paths) - len(pending)
        print(f"Plan: added={added} updated={updated} skipped={skipped}", flush=True)

        if pending:
            for start in range(0, len(pending), BATCH_SIZE):
                group = pending[start:start + BATCH_SIZE]
                index_batch(session, store_id, group)
                print(f"Submitted {start + len(group)}/{len(pending)}", flush=True)
            versions = read_versions(session, store_id, hashes)

        # Also recover from an interrupted run that left two completed copies.
        for article_id, digest in hashes.items():
            copies = versions.get(article_id, {})
            keep = next((fid for fid, value in copies.items() if value == digest), None)
            if not keep:
                raise RuntimeError(f"Missing indexed version for {article_id}")
            for file_id in copies:
                if file_id != keep:
                    request(session, "DELETE", f"{endpoint}/{file_id}")

        changed = {p.stem for p in pending}
        log_indexing(session, store_id, set(hashes), set(hashes) - changed, audit)
        print(f"Sync complete: added={added} updated={updated} skipped={skipped}")


def main(pilot_only: bool = False, audit: bool = False):
    """Sync the saved Markdown files without running the scraper."""
    folder = ROOT / "articles"
    guide = folder / f"{YOUTUBE_ID}.md"
    paths = [guide]
    if not pilot_only:
        paths.extend(p for p in sorted(folder.glob("*.md"))
                     if p.stem.isdigit() and p != guide)
    if not guide.is_file() or (not pilot_only and len(paths) < MIN_ARTICLES):
        raise SystemExit("Check local articles and the YouTube guide first.")
    sync_articles(paths, api_key(), audit)


if __name__ == "__main__":
    try:
        main()
    except (requests.RequestException, RuntimeError, OSError, KeyError, ValueError) as error:
        raise SystemExit(f"Upload stopped: {error}") from None

