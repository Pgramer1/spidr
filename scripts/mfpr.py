"""Print matched-FPR recall and realised FPR from saved evaluation runs."""

import argparse
import json
from collections import defaultdict
from pathlib import Path
from statistics import mean, pstdev


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "files", nargs="*", type=Path, help="JSONL files (default: results/*.jsonl)"
    )
    args = parser.parse_args()
    paths = args.files or sorted(Path("results").glob("*.jsonl"))
    if not paths:
        parser.error("no result files found")

    groups: dict[tuple[str, str, str, str], dict[int, dict]] = defaultdict(dict)
    for path in paths:
        with path.open(encoding="utf-8") as results:
            for line in results:
                if not line.strip():
                    continue
                row = json.loads(line)
                group = row["dataset"], row.get("variant") or "", row["experiment"], row["label"]
                groups[group][row["seed"]] = row

    columns = [
        ("test_roc_recall@fpr0.01", "Recall at 1% FPR", 1),
        ("test_roc_recall@fpr0.001", "Recall at 0.1% FPR", 1),
        ("test_realised_fpr@0.01", "Realised FPR (val 1% threshold), %", 100),
    ]
    print("Dataset\tVariant\tExperiment\tModel\tSeeds\t" + "\t".join(c[1] for c in columns))
    for group, seeds in groups.items():
        values = [*group, str(len(seeds))]
        for key, _, scale in columns:
            scores = [row[key] for row in seeds.values() if row.get(key) is not None]
            if scores:
                values.append(f"{scale * mean(scores):.3f} +/- {scale * pstdev(scores):.3f}")
            else:
                values.append("-")
        print("\t".join(values))


if __name__ == "__main__":
    main()
