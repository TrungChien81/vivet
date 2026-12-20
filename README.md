# Vivet

A daily Python job turns 30 English Help Center articles into Markdown and syncs changes to the OpenAI vector store `vivet-knowledge-base`. It fetches the YouTube guide by ID, then follows Zendesk pagination until it has 29 more valid, distinct articles. Set `ARTICLE_LIMIT` to increase the sample. Articles outside the current sample are left untouched.

## Run locally

Use Python 3.14+ and an OpenAI project key with Files and Vector Stores access. Copy `.env.sample` to `.env` and set `OPENAI_API_KEY`, or export `API_KEY`. The sync writes to the selected project's store.

```sh
python -m pip install -r requirements.txt
python -m unittest -v
python main.py
```

Alternatively, run once with Docker and the local environment file.

```sh
docker build -t vivet .
docker run --rm --env-file .env vivet
```

## Daily job

[GitHub Actions logs](https://github.com/TrungChien81/vivet/actions/workflows/daily.yml) · [Last verified run](docs/last-run.txt)

Set the repository secret `OPENAI_API_KEY`. The workflow runs daily at 00:17 UTC (07:17 Vietnam) or manually via **Run workflow**. Each run compares SHA-256 hashes of Markdown with normalized line endings against vector store file attributes. It uploads new and changed articles, verifies indexing, then detaches superseded copies. Original Files API objects are retained. The final log reports added, updated and skipped counts.

## Retrieval check

OpenAI automatically indexes Markdown with 800-token chunks and 400-token overlap to preserve context across boundaries. Search results give a [lower bound on distinct retrievable chunks](docs/index-audit.txt), not an exact embedding count.

In the Responses Playground, paste the [OptiBot prompt](docs/system-prompt.txt), enable File Search on the store above and ask “How do I add a YouTube video?”

![Playground answer with source URL and Markdown citation](docs/assistant-answer.png)

