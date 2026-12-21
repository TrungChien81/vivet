"""Ask one OptiSigns support question using the existing vector store."""

import sys

import requests

from uploader import ROOT, STORE_NAME, api_key, list_items, request


def ask(question: str) -> tuple[str, list[str]]:
    """Return the answer and unique files cited by the model."""
    prompt = (ROOT / "docs/system-prompt.txt").read_text(encoding="utf-8")
    with requests.Session() as session:
        session.headers["Authorization"] = f"Bearer {api_key()}"
        stores = list_items(session, "/vector_stores")
        store_id = next((s["id"] for s in stores if s["name"] == STORE_NAME), None)
        if not store_id:
            raise RuntimeError(f"Store {STORE_NAME} not found. Run main.py first.")

        result = request(session, "POST", "/responses", json={
            "model": "gpt-6-luna",
            "instructions": prompt,
            "input": question,
            "store": False,
            "tools": [{
                "type": "file_search",
                "vector_store_ids": [store_id],
                "max_num_results": 4,
            }],
            "tool_choice": "required",
        })

    if result.get("status") != "completed":
        raise RuntimeError(f"Response status: {result.get('status')}")
    answers = []
    sources = set()
    for item in result["output"]:
        if item["type"] != "message":
            continue
        for part in item["content"]:
            if part["type"] == "output_text":
                answers.append(part["text"])
                for citation in part.get("annotations", []):
                    if citation["type"] == "file_citation":
                        sources.add(citation["filename"])
    if not answers:
        raise RuntimeError("No answer returned.")
    return "\n".join(answers), sorted(sources)


def main() -> None:
    """Run the sample question or use the question from the command line."""
    question = " ".join(sys.argv[1:]).strip() or "How do I add a YouTube video?"
    print(f"QUESTION\n{question}", flush=True)
    try:
        answer, sources = ask(question)
    except (requests.RequestException, RuntimeError, ValueError, OSError) as error:
        raise SystemExit(f"Ask failed: {error}") from None
    print(f"\nANSWER\n{answer}")
    print("\nSOURCES")
    print("\n".join(sources) or "No file citations returned.")


if __name__ == "__main__":
    main()
