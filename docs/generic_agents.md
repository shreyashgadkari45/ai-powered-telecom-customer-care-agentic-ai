# Generic Agent Registry

Agents are defined through `graph/agent_registry.py`.

To add a new agent without changing the workflow code:

1. Copy `graph/custom_agents.example.json` to `graph/custom_agents.json`.
2. Add an agent object with:
   - `name`: route name, such as `warranty`
   - `description`: what the supervisor should use it for
   - `intent`: intent label to store in state
   - `prompt`: specialist system prompt
   - `tool_groups`: groups from the list below
   - `keywords`: phrases for fast local routing
   - `request_keywords`: phrases that mean the customer is making a request, not reporting a complaint
   - `response_guidelines`: optional voice behavior rules used by generic fast replies
3. Restart the backend so LangGraph rebuilds with the new agent node.

Available tool groups:

- `memory`
- `network`
- `voice_sms`
- `recharge`
- `billing`
- `sim`
- `broadband`
- `roaming`
- `account`
- `ticketing`
- `ecommerce`

Prompt drafting:

Use the LLM prompt factory at setup/admin time. It returns a complete `custom_agents.json` entry, including the specialist prompt, routing keywords, request keywords, tool groups, and voice response behavior.

Example:

```powershell
.venv\Scripts\python.exe scripts\draft_agent.py --name account --topic "Account support" --responsibilities "login issues, password reset, blocked account, KYC, profile updates, email or phone number changes" --tool-groups memory,account,ticketing
```

After reviewing the output, append it directly:

```powershell
.venv\Scripts\python.exe scripts\draft_agent.py --name account --topic "Account support" --responsibilities "login issues, password reset, blocked account, KYC, profile updates, email or phone number changes" --tool-groups memory,account,ticketing --append
```

Do not generate prompts during live calls; that increases latency and makes behavior less predictable. Live calls use the saved prompt and the generic fast-response rules from the agent spec.
