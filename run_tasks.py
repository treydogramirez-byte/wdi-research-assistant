"""Command line for the World Development Indicators research assistant.

Usage:
    python run_tasks.py --task "What was the population of the United States in 2023?"
    python run_tasks.py --task "..." --offline     # fixtures only, no network
    python run_tasks.py --task "..." --live        # ask Ollama qwen3:4b for the plan
    python run_tasks.py --task "..." --log logs/my_run.jsonl
"""

import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import agent


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--task", required=True,
                        help="the research question to answer")
    parser.add_argument("--offline", action="store_true",
                        help="use only the local fixtures, no network")
    parser.add_argument("--live", action="store_true",
                        help="plan with Ollama qwen3:4b (falls back to local)")
    parser.add_argument("--log", default=None,
                        help="where to write the JSONL trajectory log")
    args = parser.parse_args()
    answer, _trajectory = agent.run(args.task, offline=args.offline,
                                    live=args.live, log_path=args.log)
    print(answer)


if __name__ == "__main__":
    main()
