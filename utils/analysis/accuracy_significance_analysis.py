import argparse
import csv
import json
import re
from pathlib import Path
from typing import Any

import numpy as np
from scipy.stats import binomtest


BENCHMARKS = (
    "MCQ",
    "ARN",
    "ARN Near",
    "ARN Far",
    "ARN High-Near",
    "ARN High-Far",
    "ARN Low-Near",
    "ARN Low-Far",
)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Compute bootstrap accuracy confidence intervals, a paired "
            "bootstrap confidence interval for the accuracy difference, and "
            "an exact McNemar p-value."
        )
    )
    parser.add_argument("--baseline", required=True, type=Path)
    parser.add_argument("--system", required=True, type=Path)
    parser.add_argument("--baseline-label", default="Baseline")
    parser.add_argument("--system-label", default="YARN")
    parser.add_argument("--benchmark", required=True, choices=BENCHMARKS)
    parser.add_argument("--bootstrap", type=int, default=10_000)
    parser.add_argument("--confidence", type=float, default=0.95)
    parser.add_argument("--seed", type=int, default=309)
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=Path("results/statistical_tests"),
    )
    return parser.parse_args()


def load_samples(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        raise FileNotFoundError(f"Missing result file: {path}")

    suffix = path.suffix.lower()

    if suffix == ".json":
        with path.open("r", encoding="utf-8") as input_file:
            payload = json.load(input_file)

        if isinstance(payload, dict) and isinstance(payload.get("samples"), list):
            samples = payload["samples"]
        elif isinstance(payload, list):
            samples = payload
        else:
            raise ValueError(
                f"{path} must contain a top-level 'samples' list or a JSON list."
            )

    elif suffix == ".jsonl":
        samples = []
        with path.open("r", encoding="utf-8") as input_file:
            for line_number, line in enumerate(input_file, start=1):
                line = line.strip()
                if not line:
                    continue
                record = json.loads(line)
                if not isinstance(record, dict):
                    raise ValueError(
                        f"{path}:{line_number} is not a JSON object."
                    )
                samples.append(record)

    elif suffix == ".csv":
        with path.open("r", encoding="utf-8", newline="") as input_file:
            samples = list(csv.DictReader(input_file))

    else:
        raise ValueError(
            f"Unsupported extension {suffix!r}; use JSON, JSONL, or CSV."
        )

    if not samples:
        raise ValueError(f"No sample records found in {path}.")
    if not all(isinstance(sample, dict) for sample in samples):
        raise ValueError(f"Every sample in {path} must be an object/row.")

    return samples


def belongs_to_benchmark(sample: dict[str, Any], benchmark: str) -> bool:
    if benchmark in {"MCQ", "ARN"}:
        return True

    category = str(sample.get("category", "")).strip().lower()
    target = benchmark.removeprefix("ARN ").strip().lower()

    if target == "near":
        return category.endswith("-near")
    if target == "far":
        return category.endswith("-far")

    return category == target


def parse_integer(value: Any, field: str, sample_index: Any) -> int:
    try:
        number = float(value)
    except (TypeError, ValueError) as error:
        raise ValueError(
            f"Sample {sample_index!r} has invalid {field}: {value!r}."
        ) from error

    if not number.is_integer():
        raise ValueError(
            f"Sample {sample_index!r} has non-integer {field}: {value!r}."
        )
    return int(number)


def parse_numeric_sequence(value: Any, field: str, sample_index: Any) -> np.ndarray:
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except json.JSONDecodeError as error:
            raise ValueError(
                f"Sample {sample_index!r} has invalid JSON in {field}."
            ) from error

    array = np.asarray(value, dtype=np.float64)
    if array.ndim != 1 or array.size == 0:
        raise ValueError(
            f"Sample {sample_index!r} must have a non-empty 1-D {field} list."
        )
    if not np.all(np.isfinite(array)):
        raise ValueError(
            f"Sample {sample_index!r} contains non-finite values in {field}."
        )
    return array


def predicted_answer(sample: dict[str, Any], sample_index: Any) -> int:
    direct_prediction = sample.get("predicted_answer")
    if direct_prediction is not None and direct_prediction != "":
        return parse_integer(
            direct_prediction, "predicted_answer", sample_index
        )

    ranks_value = sample.get("ranks")
    if ranks_value is not None and ranks_value != "":
        ranks = parse_numeric_sequence(ranks_value, "ranks", sample_index)
        return int(np.argmin(ranks))

    scores_value = sample.get("scores")
    if scores_value is not None and scores_value != "":
        scores = parse_numeric_sequence(scores_value, "scores", sample_index)
        return int(np.argmax(scores))

    raise ValueError(
        f"Sample {sample_index!r} needs predicted_answer, ranks, or scores."
    )


def correctness_by_index(
    path: Path, benchmark: str
) -> dict[int, int]:
    samples = load_samples(path)
    correctness: dict[int, int] = {}

    for row_number, sample in enumerate(samples):
        if not belongs_to_benchmark(sample, benchmark):
            continue

        raw_index = sample.get("sample_index", row_number)
        sample_index = parse_integer(raw_index, "sample_index", raw_index)
        if sample_index in correctness:
            raise ValueError(f"Duplicate sample index {sample_index} in {path}.")

        if "correct_answer" not in sample:
            raise ValueError(
                f"Sample {sample_index} in {path} has no correct_answer."
            )

        correct = parse_integer(
            sample["correct_answer"], "correct_answer", sample_index
        )
        prediction = predicted_answer(sample, sample_index)
        correctness[sample_index] = int(prediction == correct)

    if not correctness:
        raise ValueError(f"No {benchmark} samples found in {path}.")

    return correctness


def bootstrap_accuracy(
    values: np.ndarray,
    n_bootstrap: int,
    confidence: float,
    rng: np.random.Generator,
) -> tuple[float, float, float]:
    bootstrap_values = np.empty(n_bootstrap, dtype=np.float64)
    sample_count = len(values)

    for iteration in range(n_bootstrap):
        indices = rng.integers(0, sample_count, size=sample_count)
        bootstrap_values[iteration] = values[indices].mean()

    alpha = 1.0 - confidence
    lower, upper = np.quantile(
        bootstrap_values, [alpha / 2.0, 1.0 - alpha / 2.0]
    )
    return float(values.mean()), float(lower), float(upper)


def compare_systems(
    baseline_by_index: dict[int, int],
    system_by_index: dict[int, int],
    n_bootstrap: int,
    confidence: float,
    seed: int,
) -> dict[str, Any]:
    baseline_keys = set(baseline_by_index)
    system_keys = set(system_by_index)
    if baseline_keys != system_keys:
        raise ValueError(
            "The systems are not aligned: "
            f"{len(baseline_keys - system_keys)} samples are missing from the "
            "system and "
            f"{len(system_keys - baseline_keys)} are missing from the baseline."
        )

    ordered_indices = sorted(baseline_keys)
    baseline = np.asarray(
        [baseline_by_index[index] for index in ordered_indices], dtype=np.int64
    )
    system = np.asarray(
        [system_by_index[index] for index in ordered_indices], dtype=np.int64
    )

    baseline_rng = np.random.default_rng(seed)
    system_rng = np.random.default_rng(seed + 1)
    difference_rng = np.random.default_rng(seed + 2)

    baseline_accuracy, baseline_lower, baseline_upper = bootstrap_accuracy(
        baseline, n_bootstrap, confidence, baseline_rng
    )
    system_accuracy, system_lower, system_upper = bootstrap_accuracy(
        system, n_bootstrap, confidence, system_rng
    )

    sample_count = len(ordered_indices)
    bootstrap_differences = np.empty(n_bootstrap, dtype=np.float64)
    for iteration in range(n_bootstrap):
        indices = difference_rng.integers(0, sample_count, size=sample_count)
        bootstrap_differences[iteration] = (
            system[indices].mean() - baseline[indices].mean()
        )

    alpha = 1.0 - confidence
    difference_lower, difference_upper = np.quantile(
        bootstrap_differences, [alpha / 2.0, 1.0 - alpha / 2.0]
    )
    observed_difference = float(system.mean() - baseline.mean())

    baseline_only_correct = int(np.sum((baseline == 1) & (system == 0)))
    system_only_correct = int(np.sum((baseline == 0) & (system == 1)))
    discordant_pairs = baseline_only_correct + system_only_correct

    if discordant_pairs == 0:
        mcnemar_pvalue = 1.0
    else:
        mcnemar_pvalue = float(
            binomtest(
                k=system_only_correct,
                n=discordant_pairs,
                p=0.5,
                alternative="two-sided",
            ).pvalue
        )

    return {
        "sample_count": sample_count,
        "baseline_accuracy": baseline_accuracy,
        "baseline_ci_lower": baseline_lower,
        "baseline_ci_upper": baseline_upper,
        "system_accuracy": system_accuracy,
        "system_ci_lower": system_lower,
        "system_ci_upper": system_upper,
        "accuracy_difference": observed_difference,
        "difference_ci_lower": float(difference_lower),
        "difference_ci_upper": float(difference_upper),
        "baseline_only_correct": baseline_only_correct,
        "system_only_correct": system_only_correct,
        "discordant_pairs": discordant_pairs,
        "mcnemar_pvalue": mcnemar_pvalue,
    }


def safe_filename(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", value.lower()).strip("_")


def save_results(
    result: dict[str, Any],
    output_dir: Path,
    benchmark: str,
    baseline_label: str,
    system_label: str,
) -> tuple[Path, Path]:
    output_dir.mkdir(parents=True, exist_ok=True)
    stem = "__".join(
        [
            safe_filename(benchmark),
            safe_filename(baseline_label),
            "vs",
            safe_filename(system_label),
        ]
    )
    json_path = output_dir / f"{stem}.json"
    csv_path = output_dir / f"{stem}.csv"

    with json_path.open("w", encoding="utf-8") as output_file:
        json.dump(result, output_file, indent=2, ensure_ascii=False)
        output_file.write("\n")

    with csv_path.open("w", encoding="utf-8", newline="") as output_file:
        writer = csv.DictWriter(output_file, fieldnames=list(result))
        writer.writeheader()
        writer.writerow(result)

    return json_path, csv_path


def format_interval(estimate: float, lower: float, upper: float) -> str:
    return f"{estimate:.3f} [{lower:.3f}, {upper:.3f}]"


def main() -> None:
    args = parse_args()
    if args.bootstrap < 1:
        raise ValueError("--bootstrap must be at least 1.")
    if not 0.0 < args.confidence < 1.0:
        raise ValueError("--confidence must be between 0 and 1.")

    baseline = correctness_by_index(args.baseline, args.benchmark)
    system = correctness_by_index(args.system, args.benchmark)
    statistics = compare_systems(
        baseline,
        system,
        n_bootstrap=args.bootstrap,
        confidence=args.confidence,
        seed=args.seed,
    )

    result = {
        "benchmark": args.benchmark,
        "baseline_label": args.baseline_label,
        "system_label": args.system_label,
        "confidence_level": args.confidence,
        "bootstrap_iterations": args.bootstrap,
        "seed": args.seed,
        **statistics,
    }
    json_path, csv_path = save_results(
        result,
        args.output_dir,
        args.benchmark,
        args.baseline_label,
        args.system_label,
    )

    print(f"Benchmark: {args.benchmark}")
    print(f"Samples: {statistics['sample_count']:,}")
    print(
        f"{args.baseline_label}: "
        + format_interval(
            statistics["baseline_accuracy"],
            statistics["baseline_ci_lower"],
            statistics["baseline_ci_upper"],
        )
    )
    print(
        f"{args.system_label}: "
        + format_interval(
            statistics["system_accuracy"],
            statistics["system_ci_lower"],
            statistics["system_ci_upper"],
        )
    )
    print(
        f"Difference ({args.system_label} - {args.baseline_label}): "
        + format_interval(
            statistics["accuracy_difference"],
            statistics["difference_ci_lower"],
            statistics["difference_ci_upper"],
        )
    )
    print(
        "Discordant pairs: "
        f"{args.baseline_label}-only correct="
        f"{statistics['baseline_only_correct']}, "
        f"{args.system_label}-only correct="
        f"{statistics['system_only_correct']}"
    )
    print(f"Exact McNemar p-value: {statistics['mcnemar_pvalue']:.6g}")
    print(f"Saved JSON: {json_path}")
    print(f"Saved CSV: {csv_path}")


if __name__ == "__main__":
    main()
