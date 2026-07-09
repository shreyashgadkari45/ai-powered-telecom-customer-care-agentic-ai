from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from graph.agent_prompt_factory import draft_agent_spec


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Draft a custom support agent config with the LLM.")
    parser.add_argument("--name", required=True, help="Agent route name, for example account or warranty.")
    parser.add_argument("--topic", required=True, help="Domain/topic the agent handles.")
    parser.add_argument("--responsibilities", required=True, help="Main issues and requests the agent should handle.")
    parser.add_argument(
        "--tool-groups",
        default="memory,ticketing",
        help="Comma-separated tool groups, for example memory,account,ticketing.",
    )
    parser.add_argument("--business-rules", default="", help="Optional company-specific rules.")
    parser.add_argument(
        "--output",
        default="graph/custom_agents.json",
        help="Where to append the generated spec when --append is used.",
    )
    parser.add_argument("--append", action="store_true", help="Append the generated spec to the output JSON file.")
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    tool_groups = [group.strip() for group in args.tool_groups.split(",") if group.strip()]
    spec = draft_agent_spec(
        agent_name=args.name,
        topic=args.topic,
        responsibilities=args.responsibilities,
        tool_groups=tool_groups,
        business_rules=args.business_rules,
    )

    if args.append:
        output_path = Path(args.output)
        if output_path.exists():
            existing = json.loads(output_path.read_text(encoding="utf-8"))
            if not isinstance(existing, list):
                raise ValueError(f"{output_path} must contain a JSON array.")
        else:
            existing = []

        existing = [row for row in existing if row.get("name") != spec["name"]]
        existing.append(spec)
        output_path.write_text(json.dumps(existing, indent=2), encoding="utf-8")
        print(f"Saved agent '{spec['name']}' to {output_path}")
    else:
        print(json.dumps(spec, indent=2))


if __name__ == "__main__":
    main()
