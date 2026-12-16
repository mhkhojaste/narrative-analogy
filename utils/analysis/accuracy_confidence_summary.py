import argparse
import csv
import json
import math
import zlib
from pathlib import Path
from typing import Any

import numpy as np


BENCHMARKS = ("MCQ", "ARN", "ARN Near", "ARN Far", "ARN High-Near", "ARN High-Far", "ARN Low-Near", "ARN Low-Far")
ARN_BENCHMARKS = ("ARN", "ARN Near", "ARN Far", "ARN High-Near", "ARN High-Far", "ARN Low-Near", "ARN Low-Far")
VALID_ARN_CATEGORIES = ("high-near", "high-far", "low-near", "low-far")
METRICS = ("n", "correct", "incorrect", "accuracy", "ci_lower", "ci_upper", "problem_free", "problems", "invalid_outputs", "ties", "missing_values", "malformed_samples", "duplicate_indices", "unknown_categories")
PREFIXES = {"MCQ": "mcq", "ARN": "arn", "ARN Near": "arn_near", "ARN Far": "arn_far", "ARN High-Near": "arn_high_near", "ARN High-Far": "arn_high_far", "ARN Low-Near": "arn_low_near", "ARN Low-Far": "arn_low_far"}
BASE_FIELDS = ("system_type", "model", "configuration", "input_representation", "scoring_function", "mapping_algorithm", "prompt_type", "voting", "confidence_level", "bootstrap_iterations", "seed")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Calculate accuracy, percentile-bootstrap confidence intervals, and output-quality counts for all configurations.")
    parser.add_argument("--yarn-dir", type=Path, default=Path("results/main_table_predictions/yarn"))
    parser.add_argument("--baseline-dir", type=Path, default=Path("results/statistical_predictions"))
    parser.add_argument("--output-csv", type=Path, default=Path("results/accuracy_confidence_summary_wide.csv"))
    parser.add_argument("--bootstrap", type=int, default=10_000)
    parser.add_argument("--confidence", type=float, default=0.95)
    parser.add_argument("--seed", type=int, default=309)
    return parser.parse_args()


def load_result_file(path: Path) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    with path.open("r", encoding="utf-8") as input_file:
        payload = json.load(input_file)

    if not isinstance(payload, dict):
        raise ValueError(f"{path} must contain a JSON object.")

    metadata = payload.get("metadata", {})
    samples = payload.get("samples")

    if not isinstance(metadata, dict):
        raise ValueError(f"{path} has invalid metadata.")

    if not isinstance(samples, list) or not samples:
        raise ValueError(f"{path} has no valid samples list.")

    if not all(isinstance(sample, dict) for sample in samples):
        raise ValueError(f"Every sample in {path} must be a JSON object.")

    return metadata, samples


def maybe_integer(value: Any) -> int | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None

    if not math.isfinite(number) or not number.is_integer():
        return None

    return int(number)


def numeric_sequence(value: Any) -> list[float | None] | None:
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except json.JSONDecodeError:
            return None

    if not isinstance(value, (list, tuple)) or not value:
        return None

    sequence: list[float | None] = []

    for item in value:
        try:
            number = float(item)
        except (TypeError, ValueError):
            sequence.append(None)
            continue

        sequence.append(number if math.isfinite(number) else None)

    return sequence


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


def expected_choice_count(dataset: str) -> int:
    if dataset == "MCQ":
        return 4

    if dataset == "ARN":
        return 2

    raise ValueError(f"Unsupported dataset: {dataset}")


def predicted_answer(sample: dict[str, Any]) -> int | None:
    direct_prediction = sample.get("predicted_answer")

    if direct_prediction is not None and direct_prediction != "":
        return maybe_integer(direct_prediction)

    ranks = numeric_sequence(sample.get("ranks"))

    if ranks is not None and all(value is not None for value in ranks):
        return int(np.argmin(np.asarray(ranks, dtype=np.float64)))

    scores = numeric_sequence(sample.get("scores"))

    if scores is not None and all(value is not None for value in scores):
        return int(np.argmax(np.asarray(scores, dtype=np.float64)))

    return None


def has_best_value_tie(sample: dict[str, Any]) -> bool:
    ranks = numeric_sequence(sample.get("ranks"))

    if ranks is not None:
        valid_ranks = [value for value in ranks if value is not None]

        if valid_ranks:
            best_rank = min(valid_ranks)

            if sum(value == best_rank for value in valid_ranks) > 1:
                return True

    scores = numeric_sequence(sample.get("scores"))

    if scores is not None:
        valid_scores = [value for value in scores if value is not None]

        if valid_scores:
            best_score = max(valid_scores)

            if sum(value == best_score for value in valid_scores) > 1:
                return True

    return False


def has_missing_yarn_values(sample: dict[str, Any], expected_choices: int, system_type: str) -> bool:
    if system_type != "YARN":
        return False

    for field in ("target_keys", "scores", "ranks"):
        if field not in sample:
            return True

    target_keys = sample.get("target_keys")

    if not isinstance(target_keys, list) or len(target_keys) != expected_choices:
        return True

    if any(value is None or value == "" for value in target_keys):
        return True

    for field in ("scores", "ranks"):
        sequence = numeric_sequence(sample.get(field))

        if sequence is None or len(sequence) != expected_choices:
            return True

        if any(value is None for value in sequence):
            return True

    return False


def evaluate_sample(sample: dict[str, Any], dataset: str, system_type: str, duplicate_index: bool) -> dict[str, int]:
    number_of_choices = expected_choice_count(dataset)
    sample_index = maybe_integer(sample.get("sample_index"))
    correct_answer = maybe_integer(sample.get("correct_answer"))
    prediction = predicted_answer(sample)
    category = str(sample.get("category", "")).strip().lower()

    invalid_correct_answer = correct_answer is None or not 0 <= correct_answer < number_of_choices
    malformed = sample_index is None or invalid_correct_answer
    invalid_output = prediction is None or not 0 <= prediction < number_of_choices
    tie = has_best_value_tie(sample)
    missing_values = has_missing_yarn_values(sample, number_of_choices, system_type)
    unknown_category = dataset == "ARN" and category not in VALID_ARN_CATEGORIES
    problem = malformed or invalid_output or tie or missing_values or duplicate_index or unknown_category
    correct = int(not invalid_correct_answer and not invalid_output and prediction == correct_answer)

    return {
        "correct": correct,
        "problem": int(problem),
        "invalid_output": int(invalid_output),
        "tie": int(tie),
        "missing_values": int(missing_values),
        "malformed": int(malformed),
        "duplicate_index": int(duplicate_index),
        "unknown_category": int(unknown_category),
    }


def bootstrap_accuracy_ci(correctness: np.ndarray, iterations: int, confidence: float, seed: int) -> tuple[float, float, float]:
    correctness = np.asarray(correctness, dtype=np.int64)

    if correctness.ndim != 1:
        raise ValueError("Correctness must be a one-dimensional array.")

    if correctness.size == 0:
        raise ValueError("Cannot bootstrap an empty correctness array.")

    if not np.all(np.isin(correctness, (0, 1))):
        raise ValueError("Correctness values must contain only 0 and 1.")

    sample_count = int(correctness.size)
    accuracy = float(correctness.mean())
    random_generator = np.random.default_rng(seed)
    bootstrap_accuracies = np.empty(iterations, dtype=np.float64)
    batch_size = min(1_000, iterations)

    for start in range(0, iterations, batch_size):
        stop = min(start + batch_size, iterations)
        current_batch_size = stop - start
        sampled_indices = random_generator.integers(0, sample_count, size=(current_batch_size, sample_count))
        bootstrap_accuracies[start:stop] = correctness[sampled_indices].mean(axis=1)

    alpha = 1.0 - confidence
    lower, upper = np.quantile(bootstrap_accuracies, [alpha / 2.0, 1.0 - alpha / 2.0])

    return accuracy, float(lower), float(upper)


def stable_seed(base_seed: int, system_type: str, model: str, configuration: str, benchmark: str) -> int:
    identifier = f"{system_type}|{model}|{configuration}|{benchmark}".encode("utf-8")
    return int((base_seed + zlib.crc32(identifier)) % (2**32))


def summarize_benchmark(samples: list[dict[str, Any]], dataset: str, benchmark: str, system_type: str, model: str, configuration: str, iterations: int, confidence: float, seed: int) -> dict[str, int | float]:
    selected_samples = [sample for sample in samples if belongs_to_benchmark(sample, benchmark)]

    if not selected_samples:
        raise ValueError(f"No samples found for {model}, {configuration}, {benchmark}.")

    index_counts: dict[int | None, int] = {}

    for sample in selected_samples:
        sample_index = maybe_integer(sample.get("sample_index"))
        index_counts[sample_index] = index_counts.get(sample_index, 0) + 1

    evaluations = []

    for sample in selected_samples:
        sample_index = maybe_integer(sample.get("sample_index"))
        duplicate_index = index_counts.get(sample_index, 0) > 1
        evaluations.append(evaluate_sample(sample, dataset, system_type, duplicate_index))

    correctness = np.asarray([evaluation["correct"] for evaluation in evaluations], dtype=np.int64)
    bootstrap_seed = stable_seed(seed, system_type, model, configuration, benchmark)
    accuracy, ci_lower, ci_upper = bootstrap_accuracy_ci(correctness, iterations, confidence, bootstrap_seed)
    problem_count = sum(evaluation["problem"] for evaluation in evaluations)

    return {
        "n": len(selected_samples),
        "correct": int(correctness.sum()),
        "incorrect": int(len(selected_samples) - correctness.sum()),
        "accuracy": accuracy,
        "ci_lower": ci_lower,
        "ci_upper": ci_upper,
        "problem_free": int(len(selected_samples) - problem_count),
        "problems": int(problem_count),
        "invalid_outputs": int(sum(evaluation["invalid_output"] for evaluation in evaluations)),
        "ties": int(sum(evaluation["tie"] for evaluation in evaluations)),
        "missing_values": int(sum(evaluation["missing_values"] for evaluation in evaluations)),
        "malformed_samples": int(sum(evaluation["malformed"] for evaluation in evaluations)),
        "duplicate_indices": int(sum(evaluation["duplicate_index"] for evaluation in evaluations)),
        "unknown_categories": int(sum(evaluation["unknown_category"] for evaluation in evaluations)),
    }


def yarn_information(metadata: dict[str, Any]) -> dict[str, Any]:
    model = str(metadata.get("model", ""))
    unit = str(metadata.get("unit", ""))
    scoring = str(metadata.get("scoring_method", ""))
    mapping = str(metadata.get("global_map", ""))

    if "conceptual" in unit or "conceptual" in mapping:
        representation = "Conceptual+Evaluative"
    elif "stage" in unit or "stage" in mapping:
        representation = "Stage"
    else:
        representation = unit

    if mapping.startswith("GED"):
        mapping_name = "GED"
    elif mapping == "Role_mapping":
        mapping_name = "Role-constrained"
    else:
        mapping_name = mapping

    configuration = f"{representation} | {scoring} | {mapping_name}"

    return {
        "system_type": "YARN",
        "model": model,
        "configuration": configuration,
        "input_representation": representation,
        "scoring_function": scoring,
        "mapping_algorithm": mapping_name,
        "prompt_type": "",
        "voting": "",
    }


def baseline_information(metadata: dict[str, Any]) -> dict[str, Any]:
    model = str(metadata.get("model", ""))
    prompt = str(metadata.get("prompt", "")).lower()
    voting = bool(metadata.get("voting", False))
    prompt_type = "CoT" if prompt.endswith("_cot") else "ZS"

    if prompt_type == "ZS" and voting:
        configuration = "LLM-ZS-MV"
    elif prompt_type == "CoT" and voting:
        configuration = "LLM-CoT-SC"
    elif prompt_type == "CoT":
        configuration = "LLM-CoT"
    else:
        configuration = "LLM-ZS"

    return {
        "system_type": "Baseline",
        "model": model,
        "configuration": configuration,
        "input_representation": "Events",
        "scoring_function": "",
        "mapping_algorithm": "Direct LLM",
        "prompt_type": prompt_type,
        "voting": voting,
    }


def collect_files(directory: Path) -> list[Path]:
    if not directory.exists():
        raise FileNotFoundError(f"Directory does not exist: {directory}")

    return sorted(path for path in directory.rglob("*.json") if "__MACOSX" not in path.parts and not path.name.startswith("._"))


def add_directory_results(rows: dict[tuple[str, str, str], dict[str, Any]], directory: Path, system_type: str, iterations: int, confidence: float, seed: int) -> None:
    for path in collect_files(directory):
        metadata, samples = load_result_file(path)
        dataset = str(metadata.get("dataset", "")).upper()

        if dataset not in {"MCQ", "ARN"}:
            raise ValueError(f"Unknown dataset in {path}: {dataset!r}")

        information = yarn_information(metadata) if system_type == "YARN" else baseline_information(metadata)
        model = str(information["model"])
        configuration = str(information["configuration"])
        row_key = (str(information["system_type"]), model, configuration)

        if row_key not in rows:
            rows[row_key] = {
                **information,
                "confidence_level": confidence,
                "bootstrap_iterations": iterations,
                "seed": seed,
            }

        benchmarks = ("MCQ",) if dataset == "MCQ" else ARN_BENCHMARKS

        for benchmark in benchmarks:
            prefix = PREFIXES[benchmark]
            summary = summarize_benchmark(samples, dataset, benchmark, system_type, model, configuration, iterations, confidence, seed)

            for metric, value in summary.items():
                column = f"{prefix}_{metric}"

                if column in rows[row_key]:
                    raise ValueError(f"Duplicate result for {model}, {configuration}, {benchmark}: {path}")

                rows[row_key][column] = value


def validate_complete_rows(rows: dict[tuple[str, str, str], dict[str, Any]]) -> None:
    expected_metric_fields = {f"{PREFIXES[benchmark]}_{metric}" for benchmark in BENCHMARKS for metric in METRICS}

    for row_key, row in rows.items():
        missing_fields = expected_metric_fields - set(row)

        if missing_fields:
            missing_text = ", ".join(sorted(missing_fields))
            raise ValueError(f"Incomplete result row {row_key}; missing: {missing_text}")


def save_wide_csv(rows: dict[tuple[str, str, str], dict[str, Any]], output_path: Path) -> None:
    validate_complete_rows(rows)

    metric_fields = tuple(f"{PREFIXES[benchmark]}_{metric}" for benchmark in BENCHMARKS for metric in METRICS)
    fieldnames = BASE_FIELDS + metric_fields
    model_order = {"Qwen3-8B-vllm": 0, "Llama-3.1-8B-vllm": 1, "GPT-4o": 2}
    system_order = {"Baseline": 0, "YARN": 1}

    ordered_rows = sorted(rows.values(), key=lambda row: (model_order.get(str(row["model"]), 99), system_order.get(str(row["system_type"]), 99), str(row["configuration"])))

    output_path.parent.mkdir(parents=True, exist_ok=True)

    with output_path.open("w", encoding="utf-8", newline="") as output_file:
        writer = csv.DictWriter(output_file, fieldnames=fieldnames)
        writer.writeheader()

        for row in ordered_rows:
            writer.writerow({field: row.get(field, "") for field in fieldnames})

    print(f"Saved {len(ordered_rows)} configurations to {output_path}")


def main() -> None:
    args = parse_args()

    if args.bootstrap < 1:
        raise ValueError("--bootstrap must be at least 1.")

    if not 0.0 < args.confidence < 1.0:
        raise ValueError("--confidence must be between 0 and 1.")

    rows: dict[tuple[str, str, str], dict[str, Any]] = {}

    add_directory_results(rows, args.yarn_dir, "YARN", args.bootstrap, args.confidence, args.seed)
    add_directory_results(rows, args.baseline_dir, "Baseline", args.bootstrap, args.confidence, args.seed)
    save_wide_csv(rows, args.output_csv)


if __name__ == "__main__":
    main()