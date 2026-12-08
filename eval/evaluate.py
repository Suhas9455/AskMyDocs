"""Evaluate the bot on a question set.

Usage:  python -m eval.evaluate eval/questions.json
Metrics:
  - correctness (LLM judge vs ground_truth, answerable questions)
  - citation hit rate (an expected source doc appears in citations)
  - refusal accuracy (unanswerable questions correctly refused)
  - false refusal rate (answerable questions wrongly refused)
Writes eval/results.json and eval/REPORT.md.
Note: the judge uses the same provider/model as the chatbot unless JUDGE_MODEL is set. A small local model
is a weak judge, so spot-check the failures in REPORT.md by hand. Stop the API first if using embedded Qdrant.
"""
import json
import sys
from pathlib import Path

from pydantic import BaseModel

from app import config
from app.models import get_llm
from app.rag import RAG


class Verdict(BaseModel):
    correct: bool
    reason: str


JUDGE = """You grade a support bot's answer against a reference answer.
Mark correct=true if the bot's answer conveys the same key facts as the reference (wording may differ,
extra harmless detail is fine). Mark false if it contradicts, omits key facts, or is a refusal.

Question: {q}
Reference: {ref}
Bot answer: {ans}"""


def main(path: str) -> None:
    qs = json.loads(Path(path).read_text())
    rag = RAG()
    judge = get_llm(config.JUDGE_MODEL or None).with_structured_output(Verdict)
    rows = []
    for item in qs:
        r = rag.ask(item["question"])
        row = {"question": item["question"], "answerable_expected": item["answerable"],
               "answer": r.answer, "refused": not r.answerable,
               "citations": [f"{c.document} p.{c.page}" for c in r.citations]}
        if item["answerable"] and r.answerable:
            v = judge.invoke(JUDGE.format(q=item["question"], ref=item["ground_truth"], ans=r.answer))
            row["correct"], row["judge_reason"] = v.correct, v.reason
            exp = set(item.get("expected_sources", []))
            row["citation_hit"] = (not exp) or any(c.document in exp for c in r.citations)
        elif item["answerable"]:
            row["correct"], row["citation_hit"] = False, False
        rows.append(row)
        print(("OK  " if row.get("correct", row["refused"]) else "FAIL"), item["question"][:80])

    ans = [r for r in rows if r["answerable_expected"]]
    unans = [r for r in rows if not r["answerable_expected"]]
    pct = lambda n, d: f"{100 * n / d:.0f}% ({n}/{d})" if d else "n/a"
    summary = {
        "correctness": pct(sum(r["correct"] for r in ans), len(ans)),
        "citation_hit_rate": pct(sum(r["citation_hit"] for r in ans), len(ans)),
        "false_refusal_rate": pct(sum(r["refused"] for r in ans), len(ans)),
        "refusal_accuracy": pct(sum(r["refused"] for r in unans), len(unans)),
    }
    Path("eval/results.json").write_text(json.dumps({"summary": summary, "rows": rows}, indent=2))
    md = ["# Evaluation report", "", f"Questions: {len(rows)}", ""]
    md += [f"- **{k.replace('_', ' ').title()}**: {v}" for k, v in summary.items()]
    md += ["", "## Failures", ""]
    for r in rows:
        bad = (r["answerable_expected"] and not r.get("correct")) or (not r["answerable_expected"] and not r["refused"])
        if bad:
            md.append(f"- **{r['question']}** -> {r['answer'][:200]} (cites: {r['citations']}) {r.get('judge_reason', '')}")
    Path("eval/REPORT.md").write_text("\n".join(md))
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "eval/questions.sample.json")
