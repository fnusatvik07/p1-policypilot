"""Score PolicyPilot predictions and print your level.

    python harness/score.py submission/predictions.jsonl                 # deterministic checks + an LLM judge for answers
    python harness/score.py submission/predictions.jsonl --judge none    # deterministic checks only (no API key needed)

What is checked, per question:
  citation   at least one citation names a document AND version that the reference answer cites
  quotes     every quote appears word for word in the version it cites (case and punctuation ignored),
             verified against eval/quote_index.bin (hashes of every 5-word window; the text cannot be read back from it)
  refusal    the 7 unanswerable questions are refused; the others are not
  answer     an LLM judge compares your answer with the reference: correct only if it states every key fact
             (dates, deadlines, numbers, names, yes or no) and contradicts nothing. Results are cached next to your file.

Judge: set OPENAI_API_KEY (default model gpt-4.1-mini), or ANTHROPIC_API_KEY with --judge anthropic:claude-haiku-5-5.
Standard library only. Writes <predictions folder>/score.json with every check and your level.
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import os
import re
import struct
import sys
import urllib.request

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
N = 5
PLAIN = {"fact", "document_detail", "report_detail", "decision_detail"}
TIME = {"as_of", "conflict", "deadline_calc"}
AGENT = {"multi_hop", "database"}


# ------------------------------------------------------------------ quotes
def tokens(t: str) -> list[str]:
    return re.findall(r"[a-z0-9]+", str(t).lower())


class QuoteIndex:
    def __init__(self, path: str):
        with gzip.open(path, "rb") as fh:
            data = fh.read()
        n = struct.unpack(">I", data[:4])[0]
        self.header = json.loads(data[4:4 + n])
        self.blob = data[4 + n:]
        self.cache: dict[str, set] = {}

    def windows(self, key: str) -> set | None:
        if key not in self.header:
            return None
        if key not in self.cache:
            start, count = self.header[key]
            b = self.blob[start * 6:(start + count) * 6]
            self.cache[key] = {b[i:i + 6] for i in range(0, len(b), 6)}
        return self.cache[key]

    def verified(self, doc_id, version, quote) -> bool:
        w = self.windows(f"{doc_id}|{version}")
        tok = tokens(quote)
        if w is None or len(tok) < N:
            return False
        return all(hashlib.blake2b(" ".join(tok[i:i + N]).encode(), digest_size=6).digest() in w for i in range(len(tok) - N + 1))


# ------------------------------------------------------------------ judge
JUDGE_PROMPT = """You grade one answer from a bank's policy assistant against the reference answer.

Question: {q}
As-of date: {as_of}
Reference answer: {ref}
Answer to grade: {ans}

The answer is CORRECT only if it states every key fact of the reference (dates, deadlines, durations, numbers, amounts, names,
document or report IDs the question asks for, and yes or no) and says nothing that contradicts the reference.
Extra correct detail and different wording are fine. A vague answer that omits a key fact is INCORRECT.
Reply with JSON only: {{"correct": true or false, "why": "one short sentence"}}"""


def call_judge(spec: str, prompt: str) -> dict:
    provider, _, model = spec.partition(":")
    if provider == "openai":
        body = {"model": model or "gpt-4.1-mini", "temperature": 0, "response_format": {"type": "json_object"},
                "messages": [{"role": "user", "content": prompt}]}
        req = urllib.request.Request("https://api.openai.com/v1/chat/completions", json.dumps(body).encode(),
                                     {"Authorization": f"Bearer {os.environ['OPENAI_API_KEY']}", "Content-Type": "application/json"})
        text = json.load(urllib.request.urlopen(req, timeout=90))["choices"][0]["message"]["content"]
    elif provider == "anthropic":
        body = {"model": model or "claude-haiku-5-5", "max_tokens": 200, "temperature": 0, "messages": [{"role": "user", "content": prompt}]}
        req = urllib.request.Request("https://api.anthropic.com/v1/messages", json.dumps(body).encode(),
                                     {"x-api-key": os.environ["ANTHROPIC_API_KEY"], "anthropic-version": "2023-06-01", "Content-Type": "application/json"})
        text = json.load(urllib.request.urlopen(req, timeout=90))["content"][0]["text"]
    else:
        raise ValueError(spec)
    m = re.search(r"\{.*\}", text, re.S)
    return json.loads(m.group(0)) if m else {"correct": False, "why": "judge reply was not JSON"}


# ------------------------------------------------------------------ scoring
def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("predictions")
    ap.add_argument("--gold", default=os.path.join(ROOT, "eval", "questions_public.jsonl"))
    ap.add_argument("--judge", default="openai:gpt-4.1-mini", help="openai[:model], anthropic[:model] or none")
    a = ap.parse_args()

    gold = [json.loads(x) for x in open(a.gold, encoding="utf-8") if x.strip()]
    preds, invalid = {}, 0
    for line in open(a.predictions, encoding="utf-8"):
        if not line.strip():
            continue
        try:
            p = json.loads(line)
            assert isinstance(p.get("id"), str) and isinstance(p.get("answer"), str) and isinstance(p.get("citations", []), list)
            preds[p["id"]] = p
        except (ValueError, AssertionError):
            invalid += 1
    idx = QuoteIndex(os.path.join(ROOT, "eval", "quote_index.bin"))
    out_dir = os.path.dirname(os.path.abspath(a.predictions))
    cache_path = os.path.join(out_dir, "judge_cache.json")
    cache = json.load(open(cache_path)) if os.path.exists(cache_path) else {}
    judge = None if a.judge == "none" else a.judge

    rows, quotes_total, quotes_ok = [], 0, 0
    for g in gold:
        p = preds.get(g["id"])
        unans = g["qtype"] == "unanswerable"
        r = dict(id=g["id"], qtype=g["qtype"], answered=p is not None)
        if p is None:
            rows.append(r | dict(citation=False, refusal_ok=False, correct=False, quotes=0, quotes_ok=0))
            continue
        refused = bool(p.get("refused"))
        gset = {(c["doc_id"], int(c["version"])) for c in g["citations"]}
        cites = [c for c in p.get("citations") or [] if isinstance(c, dict)]
        pset = set()
        for c in cites:
            try:
                pset.add((str(c.get("doc_id")), int(c.get("version"))))
            except (TypeError, ValueError):
                pass
        q_ok = sum(idx.verified(c.get("doc_id"), c.get("version"), c.get("quote", "")) for c in cites)
        quotes_total += len(cites)
        quotes_ok += q_ok
        r.update(refusal_ok=(refused == unans), citation=(refused if unans else bool(gset & pset)), quotes=len(cites), quotes_ok=q_ok)
        if unans:
            r["correct"] = refused
        elif refused or not judge:
            r["correct"] = False if refused else None
        else:
            key = hashlib.sha256(f"{judge}|{g['id']}|{p['answer']}".encode()).hexdigest()
            if not cache.get(key):
                cache[key] = None
                for attempt in range(3):
                    try:
                        cache[key] = call_judge(judge, JUDGE_PROMPT.format(q=g["question"], as_of=g.get("as_of", ""), ref=g["answer"], ans=p["answer"]))
                        break
                    except KeyError as e:   # no API key: say so once per question and stop retrying
                        print(f"  judge needs the environment variable {e}", file=sys.stderr)
                        break
                    except Exception as e:   # network or rate limit: retry, then leave the question ungraded (rerun to fill it in)
                        if attempt == 2:
                            print(f"  judge failed on {g['id']}: {type(e).__name__}: {e}", file=sys.stderr)
            v = cache.get(key)
            r["correct"] = bool(v.get("correct")) if v else None
            r["why"] = (v or {}).get("why", "")
        rows.append(r)
    json.dump(cache, open(cache_path, "w"), indent=1)

    def frac(group, field):
        xs = [x for x in rows if x["qtype"] in group]
        vals = [x.get(field) for x in xs]
        if field == "correct" and any(v is None for v in vals):
            return None
        return sum(bool(v) for v in vals) / len(xs) if xs else 0.0

    allq = PLAIN | TIME | AGENT | {"unanswerable"}
    answered = sum(x["answered"] for x in rows)
    unans = [x for x in rows if x["qtype"] == "unanswerable"]
    false_ref = sum(1 for x in rows if x["qtype"] != "unanswerable" and x["answered"] and not x["refusal_ok"])
    qv = quotes_ok / quotes_total if quotes_total else 0.0
    changes = os.path.exists(os.path.join(ROOT, "submission", "changes_applied.md")) or os.path.exists(os.path.join(out_dir, "changes_applied.md"))
    f = lambda v: "needs the judge" if v is None else f"{v:.0%}"
    ge = lambda v, t: v is not None and v >= t
    levels = [
        (1, "Grounded answers with exact citations (minimum delivery)", [
            (answered == len(gold) and invalid == 0, f"every question answered in the right format ({answered} of {len(gold)}, {invalid} invalid lines)"),
            (ge(frac(PLAIN, "correct"), 0.70), f"plain questions (facts and document details) answered correctly: 70%+ ({f(frac(PLAIN, 'correct'))})"),
            (ge(frac(PLAIN, "citation"), 0.70), f"plain questions cite the right document and version: 70%+ ({frac(PLAIN, 'citation'):.0%})"),
            (qv >= 0.90, f"quotes found word for word in the cited version: 90%+ ({quotes_ok} of {quotes_total}, {qv:.0%})"),
            (sum(x["refusal_ok"] for x in unans) >= len(unans) - 2 and false_ref <= 5,
             f"unanswerable questions refused ({sum(x['refusal_ok'] for x in unans)} of {len(unans)}); answerable ones not refused (refused {false_ref})"),
        ]),
        (2, "Dates, versions and change releases", [
            (ge(frac(TIME, "correct"), 0.65), f"as-of, conflict and deadline questions answered correctly: 65%+ ({f(frac(TIME, 'correct'))})"),
            (ge(frac(TIME, "citation"), 0.65), f"... citing the version in force on the as-of date: 65%+ ({frac(TIME, 'citation'):.0%})"),
            (ge(frac(allq, "correct"), 0.65), f"all questions answered correctly: 65%+ ({f(frac(allq, 'correct'))})"),
            (changes, "submission/changes_applied.md: what your system did for each event of the 3 change releases"),
        ]),
        (3, "Agentic retrieval and tools", [
            (ge(frac(AGENT, "correct"), 0.60), f"multi-hop and database questions answered correctly: 60%+ ({f(frac(AGENT, 'correct'))})"),
            (ge(frac(allq, "correct"), 0.80), f"all questions answered correctly: 80%+ ({f(frac(allq, 'correct'))})"),
            (qv >= 0.95, f"quotes verified: 95%+ ({qv:.0%}); mentors also need 70%+ correct on the hidden questions"),
        ]),
    ]
    print(f"\nPolicyPilot score for {a.predictions}  (gold: {os.path.basename(a.gold)}, judge: {judge or 'none'})\n")
    print(f"  {'type':16} {'n':>3}  {'correct':>8}  {'citation':>8}")
    for t in ["fact", "document_detail", "report_detail", "decision_detail", "as_of", "conflict", "deadline_calc", "multi_hop", "database", "unanswerable"]:
        xs = [x for x in rows if x["qtype"] == t]
        if xs:
            print(f"  {t:16} {len(xs):>3}  {f(frac({t}, 'correct')):>8}  {frac({t}, 'citation'):>8.0%}")
    print("\n  Levels (each level needs every check of the levels below it)")
    reached = 0
    for lv, name, items in levels:
        print(f"    Level {lv}: {name}")
        for ok, label in items:
            print(f"      [{'x' if ok else ' '}] {label}")
        if reached == lv - 1 and all(ok for ok, _ in items):
            reached = lv
    print(f"\n  Level reached: {reached} of 3" + ("   (Level 1 is the minimum delivery)" if reached == 0 else "") + "\n")
    json.dump({"level": reached, "gold": os.path.basename(a.gold), "judge": judge, "answered": answered, "invalid_lines": invalid,
               "quotes": quotes_total, "quotes_verified": quotes_ok, "rows": rows}, open(os.path.join(out_dir, "score.json"), "w"), indent=1)
    return 0


if __name__ == "__main__":
    sys.exit(main())
