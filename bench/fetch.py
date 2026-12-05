"""Download the benchmark datasets into bench/data/ (git-ignored).

SemEval-2026 Task 13 (Apache-2.0): https://huggingface.co/datasets/DaniilOr/SemEval-2026-Task13
AIGCodeSet (CDLA-Permissive-2.0): https://huggingface.co/datasets/basakdemirok/AIGCodeSet
"""

import sys
import urllib.request
from pathlib import Path

DATA = Path(__file__).parent / "data"
FILES = {
    "semeval_val.parquet": "https://huggingface.co/datasets/DaniilOr/SemEval-2026-Task13/resolve/main/"
                           "task_a/task_a_validation_set.parquet",
    "aig_llm.csv": "https://huggingface.co/datasets/basakdemirok/AIGCodeSet/resolve/main/data/created_dataset_with_llms.csv",
    "aig_human.csv": "https://huggingface.co/datasets/basakdemirok/AIGCodeSet/resolve/main/data/human_selected_dataset.csv",
}


def main() -> int:
    DATA.mkdir(exist_ok=True)
    for name, url in FILES.items():
        target = DATA / name
        if target.exists():
            print(f"have {name}")
            continue
        print(f"fetching {name}")
        partial = target.with_suffix(".part")
        urllib.request.urlretrieve(url, partial)
        partial.rename(target)
    return 0


if __name__ == "__main__":
    sys.exit(main())
