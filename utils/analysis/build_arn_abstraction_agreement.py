import argparse
import json
from pathlib import Path

FAR_CATEGORIES = ("high-far", "low-far")
NEAR_CATEGORIES = ("high-near", "low-near")
VALID_CATEGORIES = FAR_CATEGORIES + NEAR_CATEGORIES
VALID_SCORING_METHODS = ("cosine", "nli")
EXPECTED_CONFIGURATIONS_PER_SAMPLE = 12

def identify_abstraction(metadata: dict) -> str | None:
    unit = str(metadata.get("unit", ""))
    mapping = str(metadata.get("global_map", ""))

    if unit == "conceptual0_evaluative" or mapping == "GED_conceptual_evaluative":
        return "Conceptual+Evaluative"

    if unit == "stage" or mapping == "GED_stage":
        return "Stage"

    return None

def normalize_mapping(metadata: dict) -> str | None:
    mapping = str(metadata.get("global_map", ""))

    if mapping == "Role_mapping":
        return "Role-constrained"

    if mapping in ("GED_conceptual_evaluative", "GED_stage"):
        return "GED"

    return None

def configuration_label(metadata: dict) -> str:
    model = str(metadata["model"])
    scoring = str(metadata["scoring_method"])
    mapping = normalize_mapping(metadata)

    return f"{model} | {scoring} | {mapping}"

def load_prediction_runs(input_dir: Path) -> dict[str, list[dict]]:
    runs = {"Conceptual+Evaluative": [], "Stage": []}

    for json_path in sorted(input_dir.glob("*__ARN__*.json")):
        with json_path.open("r", encoding="utf-8") as file:
            data = json.load(file)

        metadata = data.get("metadata", {})
        samples = data.get("samples", [])
        abstraction = identify_abstraction(metadata)
        scoring = str(metadata.get("scoring_method", ""))
        mapping = normalize_mapping(metadata)

        if abstraction is None or scoring not in VALID_SCORING_METHODS or mapping is None:
            continue

        samples_by_index = {int(sample["sample_index"]): sample for sample in samples}
        runs[abstraction].append({"file": str(json_path), "label": configuration_label(metadata), "metadata": metadata, "samples": samples_by_index})

    for abstraction, abstraction_runs in runs.items():
        labels = [run["label"] for run in abstraction_runs]

        if len(abstraction_runs) != EXPECTED_CONFIGURATIONS_PER_SAMPLE:
            raise ValueError(f"Expected {EXPECTED_CONFIGURATIONS_PER_SAMPLE} {abstraction} runs, but found {len(abstraction_runs)}. Found: {labels}")

        if len(labels) != len(set(labels)):
            raise ValueError(f"Duplicate configuration labels found for {abstraction}: {labels}")

    return runs

def validate_alignment(runs: dict[str, list[dict]]) -> dict[int, dict]:
    all_runs = runs["Conceptual+Evaluative"] + runs["Stage"]
    reference_samples = all_runs[0]["samples"]
    sample_information = {}

    for sample_index, sample in reference_samples.items():
        category = str(sample["category"])
        correct_answer = sample["correct_answer"]

        if category not in VALID_CATEGORIES:
            raise ValueError(f"Unknown ARN category for sample {sample_index}: {category}")

        sample_information[sample_index] = {"category": category, "correct_answer": correct_answer}

    for run in all_runs:
        if set(run["samples"]) != set(reference_samples):
            raise ValueError(f"Sample indices do not align in {run['file']}")

        for sample_index, reference in sample_information.items():
            sample = run["samples"][sample_index]

            if str(sample["category"]) != reference["category"]:
                raise ValueError(f"Category mismatch for sample {sample_index} in {run['file']}")

            if sample["correct_answer"] != reference["correct_answer"]:
                raise ValueError(f"Correct-answer mismatch for sample {sample_index} in {run['file']}")

    return sample_information

def create_agreement_records(runs: dict[str, list[dict]], sample_information: dict[int, dict]) -> list[dict]:
    records = []

    for sample_index in sorted(sample_information):
        category = sample_information[sample_index]["category"]
        correct_answer = sample_information[sample_index]["correct_answer"]
        abstraction = "Conceptual+Evaluative" if category in FAR_CATEGORIES else "Stage"
        relevant_runs = runs[abstraction]
        correct_configs = []
        incorrect_configs = []

        for run in relevant_runs:
            sample = run["samples"][sample_index]
            predicted_answer = sample.get("predicted_answer")

            if predicted_answer == correct_answer:
                correct_configs.append(run["label"])
            else:
                incorrect_configs.append(run["label"])

        correct_configs.sort()
        incorrect_configs.sort()
        correct_count = len(correct_configs)
        incorrect_count = len(incorrect_configs)

        if correct_count + incorrect_count != EXPECTED_CONFIGURATIONS_PER_SAMPLE:
            raise ValueError(f"Unexpected configuration count for sample {sample_index}")

        records.append({"sample_index": sample_index, "category": category, "abstraction": abstraction, "total_configs": EXPECTED_CONFIGURATIONS_PER_SAMPLE, "correct_count": correct_count, "incorrect_count": incorrect_count, "correct_rate": correct_count / EXPECTED_CONFIGURATIONS_PER_SAMPLE, "correct_configs": correct_configs, "incorrect_configs": incorrect_configs})

    return records

def main() -> None:
    parser = argparse.ArgumentParser(description="Aggregate ARN correctness across abstraction-specific YARN configurations.")
    parser.add_argument("--input-dir", type=Path, default=Path("results/main_table_predictions/yarn"))
    parser.add_argument("--output", type=Path, default=Path("results/human_analysis/arn_abstraction_agreement.json"))
    args = parser.parse_args()

    if not args.input_dir.is_dir():
        raise FileNotFoundError(f"Input directory does not exist: {args.input_dir}")

    runs = load_prediction_runs(args.input_dir)
    sample_information = validate_alignment(runs)
    records = create_agreement_records(runs, sample_information)
    args.output.parent.mkdir(parents=True, exist_ok=True)

    with args.output.open("w", encoding="utf-8") as file:
        json.dump(records, file, indent=2, ensure_ascii=False)

    category_counts = {category: sum(record["category"] == category for record in records) for category in VALID_CATEGORIES}
    print(f"Saved {len(records)} samples to {args.output}")
    print(f"Category counts: {category_counts}")
    print(f"Conceptual+Evaluative configurations: {len(runs['Conceptual+Evaluative'])}")
    print(f"Stage configurations: {len(runs['Stage'])}")

if __name__ == "__main__":
    main()