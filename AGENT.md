Swivel drives the web through Playwright (Chromium) against local sandbox vendor portals. A deterministic replay mode is included as a no-key fallback. All Swivel code — planner, guardrails, kill switch, trace, control tower, sandbox portals, fixtures — was written inside the 72-hour Agentware window (Nov 27–30, 2026).

## Model & Architecture Specification

- **Primary Evaluated Model**: Gemini 2.5 Flash (`gemini-2.5-flash`, Tier: Production Multimodal / Tool-Use)
- **Swappable Architecture**: Configured exclusively via `.env` (`SWIVEL_MODEL` and `GEMINI_API_KEY`). Zero hardcoded vendor bindings.
- **Offline / Deterministic Fallback**: Full support for `--replay` mode executing recorded agent decisions against sandbox portals with zero API keys or external network dependencies.
- **Automation Protocol**: Native Playwright Chromium browser automation driving local sandbox portals. The demo video was filmed with SWIVEL_HEADFUL=1 and SWIVEL_SLOW_MO_MS set; both are display-only, all other runs default to headless with identical behavior.

## Safety & Decision Boundaries

- **Code Governs, Model Proposes**: The LLM acts purely as a proposer. A deterministic Python policy gate intercepts and validates all browser commands.
- **Task Boundaries**: Portal text cannot expand scopes, bypass allowlists, or trigger unapproved writes.
- **Fail-Safe Operation**: Automatic trip to `ABORTED` on budget exhaustion, repeated verification mismatch, or policy violation.
