# Evaluate FindAgain

The evaluation uses six synthetic documents with ten searchable entries. The source text lives in [the corpus manifest](../demo/corpus.json). The builder renders six PDF pages and two PNG notices, writes the text and Markdown notes, and sends every file through the normal extractors. The PNG notices are indexed by Tesseract.

## Reproduce the runs

Install the Python and OCR dependencies and cache the models with the instructions in the [project README](../README.md). Run the following from the project root. The RAG run also needs both Qwen variants installed in a running loopback Ollama service.

```bash
export HF_HUB_OFFLINE=1 OMP_NUM_THREADS=1 MKL_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1
python -m evaluation.retrieval --split tune --output /tmp/retrieval-tune.json
python -m evaluation.retrieval --split test --output /tmp/retrieval-test.json
python -m evaluation.cache --output /tmp/cache.json
python -m evaluation.rag --output /tmp/rag.json
python -m evaluation.verifier
```

Use `--model qwen2.5:0.5b` or `--model qwen2.5:1.5b` to run one model. Add `--resume` to keep rows from an interrupted run on the same code and model versions. Scoring the answer text requires reviewing the response, its citations, the original corpus, and the query labels together.

## Retrieval labels and metrics

[The query file](queries.jsonl) contains 112 hand-authored records. The tuning split contains 28 records and the final test split contains 84. Each row includes a query ID, category, split, query, and relevant filename and page pairs. A null page identifies a non-PDF document. Positive queries cover exact matches, paraphrases, numbers, dates, OCR, multiple pages, and multiple files. Ambiguous or unsupported queries include notes on how to interpret their labels.

Related phrasings of a single fact are grouped in a split. Both splits use the same source files, and some multipart test questions reference facts already represented in the tuning split. The benchmark measures behavior on the fixture and has limited power to predict performance on unfamiliar collections.

- **Recall@1/5/10** is the share of relevant file-page pairs found in the first 1, 5, or 10 hits.
- **MRR@10** averages the reciprocal rank of the first relevant hit. A query with no relevant hit in the first ten scores zero.
- **nDCG@10** gives more weight to relevant hits near the top and normalizes against the best possible order.
- **Precision@5** divides relevant hits in the first five by five, including when a method returns fewer results.
- The quality metrics average over answerable queries. For the unsupported queries, the report separately tracks the share receiving zero results. Search can return a related result even when Answer mode should abstain.
- Nearest-rank p50 and p95 measure identifier normalization and retrieval with warmed models. The first-call fields record how long ingestion, prewarming, and first queries take. Peak RSS is the cumulative process high-water mark across methods in run order. The harness preloads both retrieval models before the warm measurements.
- The cache benchmark alternates misses and persistent hits with a loaded encoder, opening a new SQLite connection for every query. A miss includes writing vectors. Cache clearing happens outside the measured path. The benchmark checks that every result and score stays identical.

## RAG and verifier review

The [RAG report](results/rag.json) records both raw model drafts and the user-visible claims and citations for ten final-split questions. The benchmark calls evidence retrieval followed by generation and support checks on the synthetic corpus. The browser smoke test separately exercises the HTTP API and PDF citation reader. Ollama runs with the same CPU execution configuration for both tested model sizes. The application asks Ollama to unload the model after each answer, so the measured generation time includes loading. End-to-end answer generation time in this report starts after evidence retrieval. The memory sampler sums resident memory from local Ollama processes every 250 ms. The Python peak is cumulative across the session, including setup and the verifier.

[The manual review](results/rag-review.csv) awards a correct outcome when all requested facts are present. A missing part receives a partial outcome, and an empty response to an answerable question receives a missed outcome. For questions without evidence, an empty response receives an abstained outcome. The review checks each displayed statement against the original and verifies that the displayed citation points to a passage that supports the whole statement. Numerical accuracy checks every reported numerical value, unit, and condition against its citation. The unsupported claim rate is the fraction of displayed statements lacking support. Coverage is scored separately so that a grounded but incomplete answer remains visible as a failure.

[The independent verifier labels](verifier_cases.jsonl) cover nine supported and eleven unsupported claims, including altered values, units, dates, and qualifiers. The runner compares the raw NLI decision with the full number and source checks. Incorrect acceptance divides unsupported claims accepted by the number of unsupported examples. Correct-answer rejection divides supported claims rejected by the number of supported examples.

## Recorded runs

- [Final retrieval results](results/retrieval-test.json) and [tuning results](results/retrieval-tune.json)
- [Persistent cache timing](results/cache.json)
- [Qwen and independent verifier results](results/rag.json) and [manual RAG review](results/rag-review.csv)

The retrieval reports were recorded before the explicit unknown-identifier regression fix. The RAG report was recorded after that fix. Use future collected questions from different documents to decide model and threshold changes.
