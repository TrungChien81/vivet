# Vivet

Vivet follows Zendesk cursors to the last page of the English OptiSigns Help Center. It saves valid articles as `articles/<id>.md` and syncs new or changed files to the OpenAI vector store `vivet-knowledge-base`. The job stops before upload on a page error, a repeated cursor, a write failure, fewer than 30 valid articles or a missing YouTube guide.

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

For a local scrape without OpenAI, run `python scraper.py`. To test a smaller sync, use `docker run --rm --env-file .env -e ARTICLE_LIMIT=30 vivet`. A sample includes the YouTube guide first. Leave the variable unset for all pages. Old files outside the current run stay untouched.

## Daily job

[GitHub Actions logs](https://github.com/TrungChien81/vivet/actions/workflows/daily.yml) · [Sample run (30 articles)](docs/last-run.txt)

Set the GitHub Actions secret `OPENAI_API_KEY`. The workflow runs daily at 00:17 UTC (07:17 Vietnam) or manually via **Run workflow**. Each run compares SHA-256 hashes of Markdown with normalized line endings against vector store file attributes. It submits changes in groups of 25 and checks the indexed hashes before detaching superseded copies. Reruns wait for pending files and skip completed versions. Original Files API objects are retained. Logs show added, updated and skipped counts.

## Retrieval check

OpenAI automatically indexes Markdown with 800-token chunks and 400-token overlap to preserve context across boundaries. Search results give a [lower bound on distinct retrievable chunks](docs/index-audit.txt), not an exact embedding count.

### Ask from the terminal

Build the image as above. The first command asks the sample question. Pass a different question in quotes to run another query.

```sh
docker run --rm --env-file .env vivet python ask.py
docker run --rm --env-file .env vivet python ask.py "How do I restore deleted content?"
```

Each command calls the OpenAI Responses API with File Search on the existing store. It requires access to `gpt-6-luna` and uses API quota. The daily sync does not run these queries.

#### Sample result

**How do I add a YouTube video?**

1. In the OptiSigns portal, go to **Files/Assets → Apps**, search for **YouTube**, and select the **YouTube** app.
2. Paste the video’s link in **URL**. Regular video, share, and Shorts links are supported. You can preview the video and optionally set captions, mute, or choose a start/end time.
3. Click **Save**.
4. To show it on a screen, go to **Screens**, click **Edit** beside the screen, choose **Asset** as the content type, select your YouTube app, then **Save**.

[How to Use YouTube with OptiSigns](https://support.optisigns.com/hc/en-us/articles/360051014713-How-to-Use-YouTube-with-OptiSigns) · Cited file [360051014713.md](articles/360051014713.md)

### Playground

In the Responses Playground, paste the [OptiBot prompt](docs/system-prompt.txt), enable File Search on the store above and ask “How do I add a YouTube video?”

![Playground answer with source URL and Markdown citation](docs/assistant-answer.png)

