# FindAgain

FindAgain is a personal file search project built in stages. The browser interface will use React with a FastAPI backend.

## Step 1 · Extract text and store it in SQLite

Use Python 3.10 or newer and SQLite 3.35 or newer with FTS5 enabled. For screenshots and scanned PDFs, install Tesseract with its English language data. Run `tesseract --list-langs` to check that `eng` is available.

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
```

Start with a short note. Then try a screenshot and a PDF you can safely use for development.

```bash
mkdir -p data
printf 'A LEFT JOIN keeps every row from the left table.\n' > data/sql-notes.txt
python -m findagain data/sql-notes.txt
python -m findagain path/to/screenshot.png path/to/lecture.pdf
```

The command prints a short preview for each file or PDF page and stores the full extracted text in `data/findagain.sqlite3`. It accepts PDF, PNG, JPEG, UTF-8 text, and Markdown. Keep your local examples under `data/` to exclude them from Git.

The [`extraction.py`](findagain/extraction.py) module reads notes directly and uses PyMuPDF to pull selectable text from PDFs. For screenshots and scanned PDF pages that have images but no selectable text, it calls Tesseract. OCR stands for *optical character recognition*. It turns letters shown as pixels into text. Compare a screenshot with its preview to see which words OCR gets right and where it struggles. [PyMuPDF text extraction guide](https://pymupdf.readthedocs.io/en/latest/recipes-text.html)

The [`storage.py`](findagain/storage.py) module writes one `files` row per source path and one `extracted_text` row per PDF page, screenshot, or note. PDF pages are numbered from 1. Screenshots and notes have a SQL `NULL` page number. Run the command again on a changed file to replace its stored text.

If you have the SQLite command-line tool, use this query to inspect the stored file names, page numbers, and text.

```bash
sqlite3 -header -column data/findagain.sqlite3 '
SELECT files.name, extracted_text.page_number, extracted_text.text
FROM extracted_text
JOIN files ON files.id = extracted_text.file_id
ORDER BY files.name, extracted_text.page_number;'
```

## Step 2 · Search by keyword

Run these queries against the SQL note you ingested in step 1. FindAgain indexes existing notes the first time you search. You can use `--database` after `search` to select a different database.

```bash
python -m findagain search "left join"
python -m findagain search "left outer join"
```

The first query finds `sql-notes.txt` because the note contains both words. The second query adds `outer`, a word missing from the note. Keyword search requires every query word to appear in the same note, screenshot, or PDF page. Try adding `outer` to the note, ingesting it again, and searching to see the index update.

In [`search.py`](findagain/search.py), **tokenization** splits a query into words. SQLite FTS5 uses its index to find rows that match those words. Then **BM25** ranks the matches using factors such as how often the words appear in each row and how rare they are across the collection. The command prints up to ten results with text from near each match. [SQLite FTS5 documentation](https://sqlite.org/fts5.html)

## Step 3 · Search by meaning

Install the semantic search dependencies in the same virtual environment. On Linux, this first command installs the CPU build of PyTorch. [PyTorch installation guide](https://pytorch.org/get-started/locally/)

```bash
python -m pip install 'torch>=2.6,<3' --index-url https://download.pytorch.org/whl/cpu
python -m pip install -r requirements-semantic.txt
```

Try the same question with both methods.

```bash
python -m findagain search "how do i keep all rows from the first table?"
python -m findagain search "how do i keep all rows from the first table?" --semantic
```

The first semantic search downloads the pretrained `all-MiniLM-L6-v2` model into `data/models/`. FindAgain processes your notes and queries on your computer. Once the model is cached, you can set `HF_HUB_OFFLINE=1` to run without network access. [Model card](https://huggingface.co/sentence-transformers/all-MiniLM-L6-v2)

In [`semantic.py`](findagain/semantic.py), the model turns your question and each passage into an **embedding**, a vector of 384 numbers. Long notes or pages are split into overlapping passages so the model can read beyond the beginning. The code compares each passage with the question using **cosine similarity**, then keeps the highest-scoring passage for each note, screenshot, or PDF page. [Sentence Transformers similarity guide](https://www.sbert.net/docs/sentence_transformer/usage/semantic_textual_similarity.html)

Try adding an unrelated note alongside your SQL note and compare their scores. A similarity score measures how close two vectors are. With a small collection, this version can return weak matches alongside stronger ones, and it recomputes embeddings on every search.

## Step 4 · Search in the browser

Start FastAPI from the project root in your Python virtual environment. If you already downloaded the embedding model in step 3, use `HF_HUB_OFFLINE=1` to reuse it offline.

```bash
python -m pip install -r requirements-web.txt
HF_HUB_OFFLINE=1 python -m uvicorn findagain.api:app --host 127.0.0.1 --no-access-log
```

If the model still needs to download, omit `HF_HUB_OFFLINE=1` on the first run. The API reads `data/findagain.sqlite3` by default. Set `FINDAGAIN_DATABASE` before starting it if you ingested into a different database.

In a second terminal, start the React development server with Node.js 20.19+ or 22.12+.

```bash
cd frontend
npm ci
npm run dev
```

Open `http://127.0.0.1:5173`. If you imported the SQL note, try each example and then submit the same question in both modes. Files ingested with the CLI are searchable in the browser immediately.

In [`main.jsx`](frontend/src/main.jsx), React stores the input, mode, and results. Submitting the form sends an HTTP request to `/api/search`. In [`api.py`](findagain/api.py), FastAPI validates the request, calls the existing Python search functions, and returns matching passages as JSON. Open `http://127.0.0.1:8000/docs` to try the API directly, then use your browser's Network tab to see the same request from React. [FastAPI query parameters guide](https://fastapi.tiangolo.com/tutorial/query-params/)

## Step 5 · Upload and open files

If you set up the web app in step 4, run `python -m pip install -r requirements-web.txt` and restart FastAPI to add upload support.

The **Your files** section lists the current collection, including files indexed from the command line. Use **Add a file** to upload a PDF, PNG, JPEG, TXT, or Markdown file up to 25 MB. FindAgain copies the file into `data/uploads/` and runs the same extraction and indexing code the CLI uses. Once the upload finishes, you can search it immediately.

Click a filename to open it. A PDF search result opens the matching page in FindAgain's reader and underlines the retrieved passage when it can locate the text on the page. Clicking another result updates the same reader. Use **Download PDF** in the reader to get the original file. Files indexed by the CLI still open from their original locations.

React sends the upload as multipart form data. FastAPI reads the file and returns its new index entry, which React adds to **Your files**. Open the Network tab and look for `POST /api/files` to see that exchange. [FastAPI file uploads guide](https://fastapi.tiangolo.com/tutorial/request-files/)

## Step 6 · Combine both rankings

Choose **Hybrid** in the browser, or run `python -m findagain search "your question" --hybrid` in the terminal. Try the same question in Semantic and Hybrid modes and compare the first few results.

Hybrid search retrieves candidates with SQLite FTS5 and the embedding model, then combines their ranks with **reciprocal rank fusion**. This step gives twice the weight to the semantic list and slightly lowers very short PDF excerpts. [Reciprocal rank fusion reference](https://www.elastic.co/docs/reference/elasticsearch/rest-apis/reciprocal-rank-fusion)

A **cross-encoder** then reads the whole question and each of the top 20 candidate passages together. That lets it use context to recognize related wording and filter weak matches. Try `what is left join` and `which query keeps all records from the first table?` and compare the hits. The cutoff is a starting point for an English-language collection and benefits from testing on your own queries. [Sentence Transformers reranking guide](https://www.sbert.net/docs/cross_encoder/usage/usage.html)

If you already cached the embedding model, download the second model once with network access before running FastAPI in offline mode. Both models run locally and use the existing `requirements-semantic.txt` dependencies.

```bash
python -c 'from findagain.hybrid import load_reranker; load_reranker()'
```

## Step 7 · Generate answers from your files

Run [Ollama](https://ollama.com/) locally and download the answer model once. Also cache the source verifier before starting FastAPI with `HF_HUB_OFFLINE=1`.

```bash
ollama pull qwen2.5:0.5b
python -c 'from findagain.answer_evidence import load_verifier; load_verifier()'
```

If Ollama is installed without a running service, start `ollama serve` in another terminal. Restart FastAPI, open FindAgain, select **Answer**, and ask a question about your files. For example, `What does a LEFT JOIN do?` works with the SQL note from step 1.

On a machine with more memory, you can pull `qwen2.5:1.5b` and set `FINDAGAIN_ANSWER_MODEL=qwen2.5:1.5b` when starting FastAPI. Both options use the same source checks. [Qwen model sizes](https://ollama.com/library/qwen2.5)

This is **retrieval-augmented generation (RAG)**. FindAgain identifies relevant files, then searches throughout the best-matching PDFs for sections and examples beyond the first results. It selects distinct details and sends up to six excerpts to the local answer model. FindAgain checks the draft's relevance, supporting excerpts, and numbers. For paraphrases, a separate language-inference model checks that the source supports the claim. When generation cannot be verified, FindAgain can show a varied set of source passages with links to the PDF pages. [Ollama structured outputs](https://docs.ollama.com/capabilities/structured-outputs) · [Source verification model](https://huggingface.co/cross-encoder/nli-MiniLM2-L6-H768)

Source verification is conservative and can reject a correct answer when the evidence is incomplete, ambiguous, or poorly extracted. When suitable evidence is available, FindAgain displays labeled source excerpts so you can read them directly. Verification checks support in the files, which may themselves contain mistakes.

## What comes next

Evaluate against a CSV of about 50 queries and deploy a demo with nonsensitive files.

## Private deployment

See the [deployment guide](docs/deployment.md) for serving the production build, persistent storage, and access controls.
