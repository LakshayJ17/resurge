# Notion and Coda research evaluation

This is a small regression fixture for an existing report. All 20 questions have a known answer in that report. The test measures retrieval from indexed findings and extraction from selected pages. It cannot measure whether the original search found every relevant page, or whether the sources themselves were correct.

## Baseline

The original report has SHA-256 `9bba256d7c29a57bd12bb3267d918c2d94ef8078853f03bae63068ac380f27de`. The saved pages have SHA-256 `ea36d3fc94c284dc47e0d15981740d801f8890a51be0a56baee8fcfeff93c9c5`. The snapshot and raw responses stay locally under `reports/.evaluation/notion-coda/` outside version control.

The expected URL and passage appeared among the first five retrieved chunks on 19 of 20 questions and in the citations on 20 of 20. The answer generator receives up to eight chunks, which allowed it to cite the passage for question 16 despite the miss in the first five. Median retrieval time including opening the store was 30 ms. Median answer generation took 1.50 s. Passage matches do not establish factual correctness of every generated sentence.

## Extraction trial

Each model received eight groups of questions from the same snapshot, in alternating order within each pair. Each group allowed one schema attempt. Transport retries and rate-limit waits still counted toward elapsed time. A normalized quote match ignores case, spacing, Markdown bold markers and apostrophe style.

| Fallback candidate | Valid batches | Extracted facts | Grounded facts | Normalized quote matches | Median time per valid batch |
| --- | ---: | ---: | ---: | ---: | ---: |
| Groq GPT-OSS 20B | 8/8 | 23 | 22 | 21 | 30.73 s |
| Gemini Gemma 4 31B | 4/8 | 23 | 22 | 22 | 95.04 s |

Gemma had three transient failures and one invalid schema. The models produced equal counts of grounded facts but distributed them differently across the questions. Counts include related facts beyond the requested answers. GPT-OSS omitted two names in the founding question, for example. The trial favors GPT-OSS for fallback availability on this workload. Gemini Flash-Lite remains the primary extractor. Check additional reports and repeat trials before drawing broader quality or latency conclusions.

## Repeat locally

From the repository root, with the project environment and configured provider keys, run the following commands. These make live model requests and consume quota. Use new file names for each run.

```sh
snapshot=reports/.evaluation/notion-coda
.venv/bin/python evals/notion_coda/retrieval.py "$snapshot" "$snapshot/retrieval-repeat.jsonl"
.venv/bin/python evals/notion_coda/extraction.py "$snapshot" "$snapshot/extraction-repeat.jsonl"
```

A different snapshot needs its own matching fact IDs, questions, passages and batch groups. The input files are a serialized ResearchReport in `report.json` and a list of serialized Page objects in `pages.json`.
