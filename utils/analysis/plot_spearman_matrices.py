from pathlib import Path
import json

import matplotlib.pyplot as plt
from matplotlib.colors import TwoSlopeNorm
import numpy as np
import pandas as pd
from scipy.stats import spearmanr


MODEL = "Qwen3-8B-vllm"
UNIT = "conceptual0_evaluative"
RANKING_DIR = Path("results/spearman_rankings")

MAPPING_SETTINGS = [
    ("Linear", "nli", "Linear"),
    ("Role-constrained", "nli", "Role_mapping"),
    ("Greedy", "nli", "Greedy"),
    ("Global optimization", "nli", "Global_mapping"),
    ("GED", "nli", "GED_conceptual_evaluative"),
]

SCORING_SETTINGS = [
    ("MiniLM cosine", "cosine", "Global_mapping"),
    ("ModernBERT cosine", "cosine_modernbert", "Global_mapping"),
    ("Mahalanobis", "mahalanobis", "Global_mapping"),
    ("NLI", "nli", "Global_mapping"),
]

BENCHMARKS = ["MCQ", "ARN Near", "ARN Far"]


def ranking_path(dataset, scoring_method, global_map):
    filename = "__".join(
        [MODEL, dataset, UNIT, scoring_method, global_map]
    )
    return RANKING_DIR / f"{filename}.json"


def load_rankings(dataset, settings):
    loaded = {}

    for label, scoring_method, global_map in settings:
        path = ranking_path(dataset, scoring_method, global_map)
        if not path.exists():
            raise FileNotFoundError(
                f"Missing ranking file: {path}\n"
                "Run run_qwen_spearman_experiments.sh first."
            )

        with path.open("r", encoding="utf-8") as input_file:
            payload = json.load(input_file)

        metadata = payload["metadata"]
        expected = {
            "model": MODEL,
            "dataset": dataset,
            "unit": UNIT,
            "scoring_method": scoring_method,
            "global_map": global_map,
        }
        for key, expected_value in expected.items():
            if metadata.get(key) != expected_value:
                raise ValueError(
                    f"Unexpected {key} in {path}: "
                    f"{metadata.get(key)!r} != {expected_value!r}"
                )

        loaded[label] = payload["samples"]

    return loaded


def belongs_to_benchmark(sample, benchmark):
    if benchmark == "MCQ":
        return True

    category = str(sample.get("category", "")).lower()
    if benchmark == "ARN Near":
        return category.endswith("-near")
    if benchmark == "ARN Far":
        return category.endswith("-far")

    raise ValueError(f"Unknown benchmark: {benchmark}")


def flatten_ranks(samples, benchmark):
    """Key each rank by sample and target so configurations align exactly."""
    flattened = {}

    for sample in samples:
        if not belongs_to_benchmark(sample, benchmark):
            continue

        target_keys = sample["target_keys"]
        ranks = sample["ranks"]
        if len(target_keys) != len(ranks):
            raise ValueError(
                f"Sample {sample['sample_index']} has inconsistent targets/ranks."
            )

        for target_key, rank in zip(target_keys, ranks):
            key = (int(sample["sample_index"]), target_key)
            if key in flattened:
                raise ValueError(f"Duplicate ranking observation: {key}")
            flattened[key] = float(rank)

    return flattened


def correlation_matrix(rankings_by_label, benchmark):
    labels = list(rankings_by_label)
    vectors = {
        label: flatten_ranks(rankings_by_label[label], benchmark)
        for label in labels
    }

    key_sets = [set(vector) for vector in vectors.values()]
    reference_keys = key_sets[0]
    for label, keys in zip(labels[1:], key_sets[1:]):
        if keys != reference_keys:
            missing = len(reference_keys - keys)
            extra = len(keys - reference_keys)
            raise ValueError(
                f"Rank observations are not aligned for {label} on {benchmark}: "
                f"{missing} missing and {extra} extra."
            )

    ordered_keys = sorted(reference_keys)
    if not ordered_keys:
        raise ValueError(f"No ranking observations found for {benchmark}.")

    matrix = np.eye(len(labels), dtype=np.float64)

    for row in range(len(labels)):
        first = np.asarray(
            [vectors[labels[row]][key] for key in ordered_keys],
            dtype=np.float64,
        )

        for column in range(row + 1, len(labels)):
            second = np.asarray(
                [vectors[labels[column]][key] for key in ordered_keys],
                dtype=np.float64,
            )
            result = spearmanr(first, second, nan_policy="raise")
            rho = float(result.statistic)
            matrix[row, column] = rho
            matrix[column, row] = rho

    return labels, matrix, len(ordered_keys)


def annotate_matrix(ax, matrix):
    for row in range(matrix.shape[0]):
        for column in range(matrix.shape[1]):
            value = matrix[row, column]
            text = "--" if not np.isfinite(value) else f"{value:.2f}"
            color = (
                "white"
                if np.isfinite(value) and abs(value) >= 0.55
                else "black"
            )
            ax.text(
                column,
                row,
                text,
                ha="center",
                va="center",
                color=color,
                fontsize=9,
                fontweight="bold" if row == column else "normal",
            )


def main():
    mapping_rankings = {
        "MCQ": load_rankings("MCQ", MAPPING_SETTINGS),
        "ARN": load_rankings("ARN", MAPPING_SETTINGS),
    }
    scoring_rankings = {
        "MCQ": load_rankings("MCQ", SCORING_SETTINGS),
        "ARN": load_rankings("ARN", SCORING_SETTINGS),
    }

    experiments = [
        (
            "Mapping algorithms",
            "NLI fixed",
            mapping_rankings,
        ),
        (
            "Scoring functions",
            "Global optimization fixed",
            scoring_rankings,
        ),
    ]

    figure, axes = plt.subplots(
        2,
        3,
        figsize=(19, 11),
        constrained_layout=True,
    )
    normalization = TwoSlopeNorm(vmin=-1.0, vcenter=0.0, vmax=1.0)
    color_map = plt.get_cmap("RdBu")
    panel_letters = iter("abcdef")
    image = None

    matrix_output_dir = RANKING_DIR / "qwen_matrices"
    matrix_output_dir.mkdir(parents=True, exist_ok=True)

    for row, (experiment_name, fixed_component, rankings) in enumerate(experiments):
        for column, benchmark in enumerate(BENCHMARKS):
            dataset = "MCQ" if benchmark == "MCQ" else "ARN"
            labels, matrix, observation_count = correlation_matrix(
                rankings[dataset],
                benchmark,
            )

            matrix_filename = (
                f"{experiment_name.lower().replace(' ', '_')}__"
                f"{benchmark.lower().replace(' ', '_')}.csv"
            )
            pd.DataFrame(matrix, index=labels, columns=labels).to_csv(
                matrix_output_dir / matrix_filename
            )

            ax = axes[row, column]
            image = ax.imshow(matrix, cmap=color_map, norm=normalization)
            ax.set_xticks(
                range(len(labels)),
                labels,
                rotation=35,
                ha="right",
            )
            ax.set_yticks(range(len(labels)), labels)
            ax.set_title(
                f"({next(panel_letters)}) {benchmark}\n"
                f"{experiment_name}; {fixed_component}",
                fontweight="bold",
                pad=12,
            )
            ax.set_xlabel(
                f"{observation_count:,} aligned candidate ranks",
                fontsize=9,
            )
            annotate_matrix(ax, matrix)

            for spine in ax.spines.values():
                spine.set_visible(False)

    colorbar = figure.colorbar(image, ax=axes, shrink=0.82, pad=0.02)
    colorbar.set_label("Spearman rank correlation ($\\rho$)")
    figure.suptitle(
        "Qwen3-8B: rank agreement across configurations\n"
        "Input representation: Conceptual + Evaluative",
        fontsize=17,
        fontweight="bold",
    )

    output_png = RANKING_DIR / "qwen_spearman_six_matrices.png"
    output_pdf = RANKING_DIR / "qwen_spearman_six_matrices.pdf"
    figure.savefig(output_png, dpi=300, bbox_inches="tight", facecolor="white")
    figure.savefig(output_pdf, bbox_inches="tight", facecolor="white")
    plt.close(figure)

    print(f"Saved: {output_png}")
    print(f"Saved: {output_pdf}")
    print(f"Saved matrix CSV files under: {matrix_output_dir}")


if __name__ == "__main__":
    main()
