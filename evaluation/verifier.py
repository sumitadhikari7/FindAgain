import json
from pathlib import Path

from findagain.answer_evidence import infer_support, verify_sources


def run():
    cases = [json.loads(line) for line in Path(__file__).with_name("verifier_cases.jsonl").read_text().splitlines()]
    raw = infer_support([(case["evidence"], case["claim"]) for case in cases])
    checks = [bool(verify_sources(case["claim"], [case["evidence"]], [1])) for case in cases]
    rows = [dict(id=case["id"], expected=case["supported"], nli=bool(predicted), checked=checked)
            for case, predicted, checked in zip(cases, raw, checks, strict=True)]
    positive = sum(row["expected"] for row in rows)
    negative = len(rows) - positive
    return {
        "supported": positive,
        "unsupported": negative,
        "rates": {
            name: {
                "incorrect_acceptance": sum(row[name] and not row["expected"] for row in rows) / negative,
                "correct_rejection": sum(not row[name] and row["expected"] for row in rows) / positive,
            }
            for name in ("nli", "checked")
        },
        "cases": rows,
    }


if __name__ == "__main__":
    print(json.dumps(run(), indent=2))
