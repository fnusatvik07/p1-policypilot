<div align="center">

# What to Submit

### PolicyPilot &nbsp;·&nbsp; `P1-POLICYPILOT`

</div>

## Checklist

| # | Deliverable | Where | Details |
|:--|:--|:--|:--|
| 1 | **Code repository** | Your Git repo | Public or shared with mentors. README with setup, one command to ingest, one command to ask a question. Never commit API keys. |
| 2 | **Predictions** | `submission/predictions.jsonl` | One line for every question in `eval/questions_public.jsonl` |
| 3 | **Architecture write-up** | `submission/ARCHITECTURE.md` | Diagram, components, graph schema, how you handle versions and dates, what you tried and dropped |
| 4 | **Evaluation report** | `submission/EVAL_REPORT.md` | Scores per question type, before and after each change release, and 5 failures you analysed |
| 5 | **Change feed log** | `submission/changes_applied.md` | What your system did for each event in each release |
| 6 | **Demo video** | Link in your README | 5 to 8 minutes |

<br>

## Predictions format

One JSON object per line:

```json
{
  "id": "Q002",
  "answer": "By the 7th business day after the notice of error (the regulatory limit is 10 business days).",
  "as_of": "YYYY-MM-DD",
  "citations": [
    {"doc_id": "CPS-SOP-211", "version": 2, "quote": "exact sentence copied from the document"}
  ],
  "reg_refs": ["12 CFR 1005.11(c)(2)"],
  "refused": false
}
```

**Rules**

- `quote` must appear word for word in the cited version.
- For questions the documents do not cover, set `"refused": true` and explain briefly in `answer`.

<br>

## Levels

| Level | Name | You need (on the 117 public questions) |
|:--|:--|:--|
| **1** | Grounded answers with exact citations (**minimum delivery**) | every question answered in the right format; 70%+ of the plain questions (facts, document, report and decision details) correct and citing the right document **and version**; 90%+ of your quotes found word for word in the version you cite; the unanswerable questions refused (at most 2 missed) and at most 5 answerable ones refused |
| **2** | Dates, versions and change releases | 65%+ of the as-of, conflict and deadline questions correct, citing the version in force on the as-of date; 65%+ correct overall; `submission/changes_applied.md` for the 3 change releases |
| **3** | Agentic retrieval and tools | 60%+ of the multi-hop and database questions correct; 80%+ correct overall; 95%+ of quotes verified; and 70%+ correct on the hidden questions the mentors run |

```bash
export OPENAI_API_KEY=...                                      # the judge that checks answers (about 1 US cent per run)
python harness/score.py submission/predictions.jsonl           # prints every check and your level
python harness/score.py submission/predictions.jsonl --judge none   # citations, quotes and refusals only, no key
```

Citations, quotes and refusals are checked exactly: quotes against `eval/quote_index.bin`, a hashed index of every document version
(it cannot be read back as text). Whether an answer is right is decided by an LLM judge that compares it with the reference answer:
it must state every key fact (dates, deadlines, numbers, names, yes or no) and contradict none. Each level needs every check of the levels below it.

<br>

## How you are graded

| Area | Weight |
|:--|--:|
| Correct answers on public **and hidden** questions (your level) | 35% |
| Citation quality (right document, right version, exact quote) | 15% |
| Dates, versions and change feed handling | 20% |
| Engineering quality (pipeline, tools, tests, reproducibility) | 15% |
| Write-up, evaluation report and demo | 15% |

<br>

## Your demo video must show

1. Ingesting the documents (briefly)
2. One question of each type: `as_of`, `conflict`, `deadline_calc`, `database`, `unanswerable`
3. A change release being applied, and an answer that changes because of it
4. Your evaluation numbers
