# YARN · Analogical Reasoning in Narratives

**Enhancing Structural Mapping with LLM-derived Abstractions for Analogical Reasoning in Narratives**

Mohammadhossein Khojasteh · Yifan Jiang · Stefano De Giorgis · Frank van Harmelen · Filip Ilievski

[![Paper](https://img.shields.io/badge/arXiv-2603.29997-b31b1b.svg)](https://arxiv.org/abs/2603.29997)

[Quick start](#quick-start) · [Generate representations](#generate-representations) · [Mapping options](#mapping-options) · [LLM baselines](#llm-baselines) · [Repository layout](#repository-layout) · [Citation](#citation)

## Overview

Given a base story and several candidates, YARN selects the candidate with the strongest analogy to the base. It uses an LLM to extract event phrases and generate abstractions **for each story independently**. The mapping component then compares the base and candidate representations, producing an alignment and a score for each candidate. You can change the input representation, scoring function, or mapping algorithm without regenerating the other components.

## Quick start

Run the commands below from the repository root. Start with the included event and abstraction caches to run a mapping experiment without calling the generative LLM again.

### Install dependencies

The experiment scripts used Python 3.11. Use a CUDA-compatible PyTorch/vLLM environment to generate representations locally with Qwen or Llama. Mapping loads the Hugging Face scoring models, so the first run needs access to their weights unless they are already cached.

```bash
python3.11 -m venv .venv
source .venv/bin/activate
python -m pip install vllm torch transformers sentence-transformers numpy pandas scipy scikit-learn networkx hungarian-algorithm matplotlib tqdm requests openai google-genai
```

The shared model helper reads `../config.json` relative to the repository root, even when running from cached representations. Create that file outside the repository with these two fields. Replace `openai_key` with your own key **only** if you are making GPT-4o calls. To download the gated Llama weights, request access on Hugging Face and authenticate in your environment. Keep real credentials out of version control.

```json
{
  "openai_key": "",
  "huggingface_key": ""
}
```

### Run a mapping experiment

This example aligns ARN narratives using Qwen's cached event phrases, conceptual abstractions, and evaluative labels. It uses cosine scoring and the role-constrained mapper.

```bash
python main.py --dataset ARN --model Qwen3-8B-vllm --task mapping --unit conceptual0_evaluative --scoring_method cosine --global_map Role_mapping --config '{"version":1001,"text_modify":"only_root"}'
```

The script prints accuracy and writes it to `results/results.csv`. Use an unused integer for `version` if the example ID already exists. The script updates an existing row when the same ID is used again, so reuse an ID across `ARN` and `MCQ` only for the **same configuration**.

| CLI flag | Supported values |
| --- | --- |
| `--dataset` | `ARN` — Analogical Reasoning on Narratives, two candidate stories; `MCQ` — StoryAnalogy-MCQ, four candidate stories |
| `--model` | `Qwen3-8B-vllm` or `Llama-3.1-8B-vllm` for local inference; `GPT-4o` for the OpenAI API |

When mapping from caches, `--model` selects which model's saved representations to load. It does not launch that model.

## Generate representations

Skip this step if you are using the cached files. To regenerate them, select a dataset and a model, then run the stages in order. **These commands overwrite the cached files for that dataset and model**; keep a copy if you want to retain the supplied outputs.

```bash
DATASET=ARN
MODEL=Qwen3-8B-vllm
mkdir -p Data_new/Units Data_new/Abstraction
python main.py --dataset "$DATASET" --model "$MODEL" --task unit_extraction --unit events
for task in timeline_extraction conceptual_abstraction_level0 evaluative_abstraction arc_abstraction stage_abstraction; do
    python main.py --dataset "$DATASET" --model "$MODEL" --task "$task" --unit events || break
done
```

| Task | What it produces | Requires, in addition to extracted events |
| --- | --- | --- |
| `timeline_extraction` | The chronological order of events | — |
| `conceptual_abstraction_level0` | A more general description of each event | — |
| `evaluative_abstraction` | An event's functional role (state, action, or outcome) and polarity | Timeline |
| `arc_abstraction` | Each event's role in the narrative arc | Timeline |
| `stage_abstraction` | One abstract label for each populated narrative stage | Narrative arc |
| `conceptual_abstraction_level1` | An optional, more general conceptual description | Level-0 conceptual abstractions |

Run `--task conceptual_abstraction_level1 --unit events` after level 0 if you want to map with `--unit conceptual1`. The mapping loader reads the timeline and narrative-arc caches even for event-only or conceptual mapping. GED currently loads all the caches in the example loop, regardless of which graph variant is selected.

## Mapping options

### Input representations

For non-GED mapping, select a representation with `--unit`. For GED, keep `--unit events` and select the graph input with `--global_map`.

| Representation | `--unit` (non-GED) | `--global_map` (GED) |
| --- | --- | --- |
| Event phrases | `events` | `GED_events` |
| Conceptual | `conceptual0` | `GED_conceptual` |
| Conceptual (more general) | `conceptual1` | — |
| Conceptual + Evaluative | `conceptual0_evaluative` | `GED_conceptual_evaluative` |
| Stage | `stage` | `GED_stage` |
| Stage + Narrative Arc | `stage_arc` | `GED_stage_arc` |

### Scoring functions

| `--scoring_method` | How units are compared |
| --- | --- |
| `cosine` | Cosine similarity on `all-MiniLM-L6-v2` embeddings |
| `cosine_modernbert` | Cosine similarity on `Alibaba-NLP/gte-modernbert-base` embeddings |
| `mahalanobis` | A distance-based score on MiniLM embeddings using Ledoit–Wolf covariance estimation |
| `nli` | MiniLM similarity adjusted by entailment, neutrality, and contradiction predictions from `roberta-large-mnli` |

### Mapping algorithms

| `--global_map` | How it aligns stories |
| --- | --- |
| `Linear` | Matches units by position |
| `Role_mapping` | Constrains alignment by narrative role; use `stage` rather than `stage_arc` for stage-based role matching |
| `Greedy` | Searches for alignments with a beam; set `top_output` in `--config` (3 for ARN or 2 for MCQ in the paper settings) |
| `Global_mapping` | Finds a maximum-score assignment using SciPy's `linear_sum_assignment` |
| `GED_*` | Compares story graphs using NetworkX graph edit distance; the suffix selects the graph representation |

For example, to run Conceptual + Evaluative GED with NLI scoring and a one-second timeout per graph comparison:

```bash
python main.py --dataset ARN --model Qwen3-8B-vllm --task mapping --unit events --scoring_method nli --global_map GED_conceptual_evaluative --config '{"version":1002,"ged_timeout":1.0}'
```

## LLM baselines

The event-level baselines use the **same extracted events** as YARN and ask the LLM to select the best target directly. Use `--task llm_mapping --unit event` (singular). The examples below use ARN; for MCQ, change both the `--dataset` value and the dataset name in the prompt identifier.

| Baseline | `prompt` for ARN | `voting` |
| --- | --- | --- |
| LLM–ZS · Zero-shot | `prompt_event_mapping_ARN_zs` | `false` |
| LLM–CoT · Zero-shot chain-of-thought | `prompt_event_mapping_ARN_cot` | `false` |
| LLM–ZS–MV · Zero-shot majority voting | `prompt_event_mapping_ARN_zs` | `true` |
| LLM–CoT–SC · Chain-of-thought self-consistency | `prompt_event_mapping_ARN_cot` | `true` |

With voting enabled, the script samples three responses at temperature 0.7 and selects the answer by vote. Without voting, it generates one response at temperature 0. Baseline results are written to `results/results_llm_mapping.csv`.

```bash
python main.py --dataset ARN --model Qwen3-8B-vllm --task llm_mapping --unit event --config '{"prompt":"prompt_event_mapping_ARN_cot","voting":true}'
```

## Repository layout

| Location | Contents |
| --- | --- |
| [`main.py`](main.py) | Command-line entry point |
| [`Data/Datasets/`](Data/Datasets/) | ARN and StoryAnalogy-MCQ benchmark files |
| [`Data/Prompts/`](Data/Prompts/) | Prompts for event extraction, abstraction generation, and LLM baselines |
| [`Data_new/Units/`](Data_new/Units/) | Cached event phrases by model and dataset |
| [`Data_new/Abstraction/`](Data_new/Abstraction/) | Cached timelines and abstractions by model and dataset |
| [`utils/Extraction/`](utils/Extraction/) | Event and abstraction extraction |
| [`utils/Mapping/`](utils/Mapping/) | Unit scoring, alignment algorithms, and graph mapping |
| [`utils/LLM_mapping/`](utils/LLM_mapping/) | Direct LLM baselines |
| [`utils/analysis/`](utils/analysis/) | Confidence intervals, rank correlations, and configuration agreement analysis |
| [`results/`](results/) | Experimental results, instance-level predictions, and correlation matrices |
| [`results/human_analysis/Output/`](results/human_analysis/Output/) | Human evaluation annotations, scoring criteria, and detailed error analysis |




## Citation

If you use YARN in your research, please cite:

```bibtex
@article{khojasteh2026enhancing,
  title={Enhancing Structural Mapping with LLM-derived Abstractions for Analogical Reasoning in Narratives},
  author={Khojasteh, Mohammadhossein and Jiang, Yifan and De Giorgis, Stefano and van Harmelen, Frank and Ilievski, Filip},
  journal={arXiv preprint arXiv:2603.29997},
  year={2026}
}
```
