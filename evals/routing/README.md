# Focused research round pilot

Question: does a focused round close a question that mattered to the brief? The unit here is a company and planned question. One correctly attributed claim can make progress on a question. Full credit requires enough evidence to answer the question as written.

## Recorded decision

Of 17 dated reports in the local archive, Swiggy (20261212-001217-swiggy-42b8) had both a report and a focused-round event from the current rule-based Workflow router. Its brief had no custom questions. An older Linear trace names a model Coordinator, and its report is unavailable locally. A completed report alone cannot reconstruct the router's original evidence or unused leads.

Run `python3 evals/routing/replay.py` from the checkout with the original local reports and events database. It reads the recorded targets, the focused agents' search/page counts, both research reviews, and the final usable fact records in each targeted topic. It makes no model calls. The judgments below are a desk review by the assistant, pending independent human labeling.

| Selected topic (empty by topic count before retry) | Evidence before retry or remaining need | Recorded outcome |
| --- | --- | --- |
| Zomato pricing | No price established. A fee schedule or membership price would be a specific lead. | No usable pricing record added. |
| Zomato target customers | Already partly answered elsewhere: overview identifies app customers and restaurant partners; product facts identify B2B supplies and B2C quick commerce (F-06e4a7bc, F-4d8dee83, F-b8186257, F-d2c6024c). The round added zero Zomato facts, so these records predate it. | No usable target-customer record added. Reuse the evidence before searching again. |
| Zomato customer sentiment | No usable sentiment record. The brief provided no special priority for this question. | No usable sentiment record added. |
| Rapido positioning | The remaining question concerned messaging and differentiators. | No usable positioning record added. |
| Rapido target customers | The retry asked which customers Rapido serves. | Three facts describe affordable mobility and commuters. They do not identify customers of Ownly, the food-delivery product competing with Swiggy. No credit for this comparison. |
| Rapido customer sentiment | The question concerned praise or complaints about Rapido. | The only accepted record (F-0a70f617) describes a complaint about **Uber**. No credit for Rapido sentiment. |

The agents reported 9 searches and 8 page reads. Recorded coverage rose from 79% to 86%. Two of six targeted cells acquired usable records; neither yielded clearly relevant new evidence for the food-delivery comparison. These counts measure the selected targets. They do not estimate the success rate of the router across runs.

## Two older briefs to retain as evaluation cases

| Saved brief | Question and evidence check | What a reviewer should ask the router to do |
| --- | --- | --- |
| Tata (20261121-215135-tata-d211) | The explicit question asks which Tata businesses face the **strongest** competition from Reliance. Facts describe Tata Neu's categories (F-84d335b8) and Jio's customers (F-d917c2bd). The saved fact set lacks the comparative evidence to rank competitive pressure. The research review instead flags empty pricing and target-customer cells. | Prioritize a targeted search for evidence comparing both companies in the same business lines. State when the evidence permits identifying overlap but cannot support a ranking. |
| Nvidia (20261205-111656-nvidia-afc1) | No custom question. The plan asks what Intel does, when it was founded, where it is based and how big it is. The review flags an empty overview, but a product record already identifies Intel's data-center GPU offering (F-9fb65adf). | Reuse the product evidence; if an Intel overview is important, target the missing fields in its corporate profile. |

These two are retrospective labels from older report versions. Neither is counted as a decision by today's router. For the next comparison, freeze first-pass question text, evidence IDs, available leads and remaining budget before routing; have a reviewer label retry versus proceed without seeing the chosen route. Score supported questions gained, unnecessary retries, searches and page reads under equal budgets.

## Checking the revised rule

Run `.venv/bin/python -m pytest -q tests/test_pipeline.py -k 'focused_round or scoped_competitor or router_prefers'` for the offline regression cases. They exercise the real workflow with scripted model responses and local test sources:

- A question about billable roles can trigger a focused round even when pricing facts already exist.
- A previously tried query does not justify another round. The router prioritizes an explicit question over a generic question on the same topic and ignores unknown question IDs.
- A product-specific comparison keeps Ownly food-delivery evidence and excludes commuter and Uber-support claims from the usable fact set and chat chunks.

The historical run did not record the question-linked leads used by the new rule. Replaying the old counts cannot establish how the new model prompts would perform on that brief. A measured before-and-after quality comparison still needs held-out briefs with equivalent budgets and reviewed outputs.
