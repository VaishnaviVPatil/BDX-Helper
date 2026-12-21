"""Score column mapping (and error detection) against the synthetic answer keys.

    python eval/run_eval.py --engine rules         # built-in mapper, free
    python eval/run_eval.py --engine claude        # optional: calls the Claude API once per file

Mapping accuracy counts every source column, decoys included: a decoy is right
only if it is left unmapped. Writes eval/results/<engine>.json.
"""

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app import engine, llm  # noqa: E402
from app.rules_mapper import column_samples, rule_map_columns  # noqa: E402
from app.parsing import read_table  # noqa: E402
from app.validation import validate  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--engine", choices=["rules", "claude"], default="rules")
    ap.add_argument("--data", default=str(ROOT / "eval" / "data"))
    args = ap.parse_args()

    files = sorted(Path(args.data).glob("*.truth.json"))
    if not files:
        sys.exit("No answer keys found. Run scripts/generate_synthetic.py first.")

    totals = dict(columns=0, correct=0, auto=0, auto_correct=0, review=0, injected=0, detected=0)
    per_file = []
    for tf in files:
        truth = json.loads(tf.read_text())
        df = read_table(truth["file"], (tf.parent / truth["file"]).read_bytes())
        if args.engine == "claude":
            proposed = engine.resolve_conflicts(llm.llm_map_columns(column_samples(df)))
        else:
            proposed = rule_map_columns(df)

        correct, wrong = 0, []
        for m in proposed:
            expected = truth["mapping"][m["source_column"]]
            ok = m["target_field"] == expected
            correct += ok
            auto = m["confidence"] >= engine.REVIEW_THRESHOLD
            totals["auto"] += auto
            totals["auto_correct"] += auto and ok
            totals["review"] += not auto
            if not ok:
                wrong.append({"column": m["source_column"], "expected": expected, "got": m["target_field"],
                              "confidence": m["confidence"]})
        totals["columns"] += len(proposed)
        totals["correct"] += correct

        # Error detection is scored with the correct mapping, so it measures the rules alone.
        field_to_col = {f: c for c, f in truth["mapping"].items() if f}
        found = {(i["rule"], i["row"]) for i in validate(df, field_to_col)["issues"]}
        detected = sum(1 for e in truth["injected_errors"] if (e["rule"], e["row"]) in found)
        totals["injected"] += len(truth["injected_errors"])
        totals["detected"] += detected

        per_file.append({"file": truth["file"], "columns": len(proposed), "correct": correct,
                         "accuracy": round(correct / len(proposed), 3), "wrong": wrong,
                         "injected_errors": len(truth["injected_errors"]), "detected": detected})
        print(f"{truth['file']:<14} mapping {correct:>2}/{len(proposed):<2}  errors found "
              f"{detected}/{len(truth['injected_errors'])}")

    summary = {
        "engine": args.engine,
        "model": llm.MODEL if args.engine == "claude" else None,
        "files": len(files),
        "mapping_accuracy": round(totals["correct"] / totals["columns"], 3),
        "auto_accepted_accuracy": round(totals["auto_correct"] / totals["auto"], 3) if totals["auto"] else None,
        "share_sent_to_review": round(totals["review"] / totals["columns"], 3),
        "error_detection_recall": round(totals["detected"] / totals["injected"], 3),
        "totals": totals,
        "per_file": per_file,
    }
    out = ROOT / "eval" / "results"
    out.mkdir(exist_ok=True)
    (out / f"{args.engine}.json").write_text(json.dumps(summary, indent=2))
    print(f"\nMapping accuracy: {summary['mapping_accuracy']:.1%}  "
          f"(auto-accepted: {summary['auto_accepted_accuracy'] or 0:.1%}, "
          f"sent to review: {summary['share_sent_to_review']:.1%})")
    print(f"Error detection recall: {summary['error_detection_recall']:.1%}")


if __name__ == "__main__":
    main()
