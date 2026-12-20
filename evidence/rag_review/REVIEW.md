# RAG development evaluation review

The 20 questions were fixed before cleanup, but the development process used their failures to improve candidate retrieval and abstention. They are not an independent held-out benchmark.

| Stage | Expected-source retrieval, top three | Generation |
| --- | --- | --- |
| Original index | 14/18 | Not measured in this stage |
| Initial article cleanup | 14/18 | 19 extractive fallbacks; one dated-source guard |
| Cleaned index plus literal candidates and abstention handling | 18/18 | 18 extractive fallbacks; one dated-source guard; one abstention |

The final run made 19 real local-model calls. The current-rate guard answered E19 before generation. None of the 18 source questions produced an accepted free-form answer in this set; the output was cited source text. Retrieval success therefore must not be presented as 100% generated-answer accuracy.

Two raw outputs show why grounding checks matter: E02 named Uber/Lyft/Via rather than the dictionary's accessible-vehicles-only condition; E06 replaced the base-fare exclusion list with adjacent tax/fee fields. Both were rejected. Several otherwise reasonable paraphrases were also rejected, and several outputs omitted citations. This strictness is a usability limitation, not proof that the raw model is reliable.

E20 originally admitted that the source did not contain net profit, but that response was replaced with unrelated excerpts. The updated prompt requests a canonical refusal; the pipeline now preserves that exact refusal as abstain. The final E20 response correctly withheld a profit figure.

Final fallback passages contain the expected source facts and resolve their citation IDs. They can be verbose and contain adjacent material; this review does not certify every possible inference from those passages. The automated fact-string checks are diagnostic only.

| Case | Expected source in top three | Final mode | Review |
| --- | --- | --- | --- |
| E01 | True | extractive fallback | Expected fact appears in cited excerpt; free-form output not accepted. |
| E02 | True | extractive fallback | Raw factual error rejected; cited excerpt retained. |
| E03 | True | extractive fallback | Expected fact appears in cited excerpt; free-form output not accepted. |
| E04 | True | extractive fallback | Expected fact appears in cited excerpt; free-form output not accepted. |
| E05 | True | extractive fallback | Expected fact appears in cited excerpt; free-form output not accepted. |
| E06 | True | extractive fallback | Raw factual error rejected; cited excerpt retained. |
| E07 | True | extractive fallback | Expected fact appears in cited excerpt; free-form output not accepted. |
| E08 | True | extractive fallback | Expected fact appears in cited excerpt; free-form output not accepted. |
| E09 | True | extractive fallback | Expected fact appears in cited excerpt; free-form output not accepted. |
| E10 | True | extractive fallback | Expected fact appears in cited excerpt; free-form output not accepted. |
| E11 | True | extractive fallback | Expected fact appears in cited excerpt; free-form output not accepted. |
| E12 | True | extractive fallback | Expected fact appears in cited excerpt; free-form output not accepted. |
| E13 | True | extractive fallback | Expected fact appears in cited excerpt; free-form output not accepted. |
| E14 | True | extractive fallback | Expected fact appears in cited excerpt; free-form output not accepted. |
| E15 | True | extractive fallback | Expected fact appears in cited excerpt; free-form output not accepted. |
| E16 | True | extractive fallback | Expected fact appears in cited excerpt; free-form output not accepted. |
| E17 | True | extractive fallback | Expected fact appears in cited excerpt; free-form output not accepted. |
| E18 | True | extractive fallback | Expected fact appears in cited excerpt; free-form output not accepted. |
| E19 | N/A | dated-source limitation | Withholds current-rate certification. |
| E20 | N/A | abstain | Abstains; no unsupported profit amount. |

Environment: Windows, llama.cpp, Qwen2.5-1.5B-Instruct Q4_K_M, temperature 0. This is separate from the earlier EC2/Ollama screenshot. Raw responses, final passages, dates, dataset hash and model label are retained in after/answers.json and after/summary.json.

A separate post-revision smoke test of the previously demonstrated WAV request question retained mode=local with the correct generated answer and citation. It is a regression example, not part of the 20-question score; see evidence/local_revision/rag_generation_smoke.json.

## Subsequent numbered-notice correction

The AWS quality-update smoke test exposed unrelated excerpts for missing Notice
20-01. Numbered queries now restrict vector search to the requested document's
source metadata; a missing requested source abstains before model generation.
Final AWS checks cover missing 20-01/99-99 and present 20-04, including an actual
Ollama call. The final unit/integration suite has 50 passing cases. The separate
retrieval-only development rerun remains 18/18 (notice_fix_retrieval/); the earlier
Windows generation results above have not been replaced with a new accuracy score.
