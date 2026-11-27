Swivel drives the web through Playwright MCP, the standard browser-automation MCP server. All Swivel code — planner, guardrails, kill switch, trace, control tower, sandbox portals, fixtures — was written inside the 72-hour Agentware window (Nov 27–30, 2026).

## Model & Architecture Specification

- **Primary Evaluated Model**: Gemini 2.5 Flash / Gemini 1.5 Flash (Tier: Production Multimodal / Tool-Use)
- **Swappable Architecture**: Configured exclusively via `.env` (`SWIVEL_MODEL` and API key). Zero hardcoded vendor bindings.
- **Offline / Deterministic Mode**: Full support for `--replay` mode executing recorded agent decisions against sandbox portals with zero API keys or external network dependencies.
- **Automation Protocol**: Playwright MCP client protocol interfacing with local sandbox portals.

## Safety & Decision Boundaries

- **Code Governs, Model Proposes**: The LLM acts purely as a proposer. A deterministic Python policy gate intercepts and validates all browser commands.
- **Task Boundaries**: Portal text cannot expand scopes, bypass allowlists, or trigger unapproved writes.
- **Fail-Safe Operation**: Automatic trip to `ABORTED` on budget exhaustion, repeated verification mismatch, or policy violation.
