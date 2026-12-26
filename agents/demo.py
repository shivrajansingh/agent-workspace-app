from typing import Any, Dict


class DemoAgent:
    """Deterministic stand-in used when the app runs in demo mode."""

    def __init__(self, name: str, system_prompt: str = "", capabilities: str = ""):
        self.name = name
        self.system_prompt = system_prompt
        self.capabilities = capabilities

    def run(self, user_prompt: str = "", **_: Any) -> str:
        prompt = " ".join((user_prompt or "").split())
        excerpt = prompt if len(prompt) <= 700 else prompt[:697] + "..."
        if self.name == "reporter":
            return (
                "Demo report\n"
                "===========\n"
                "Summary: a simulated reporting pass completed without calling an LLM.\n\n"
                "Source material:\n"
                f"{excerpt or '(no input provided)'}\n\n"
                "Next step: add a provider API key and disable demo mode for live output."
            )
        if self.name == "tester":
            return (
                "Demo test review\n"
                "----------------\n"
                "Checks: input handling, empty input, long input, and failure reporting.\n"
                "Verdict: PASS (simulated). No live code was executed.\n\n"
                f"Reviewed material:\n{excerpt or '(no input provided)'}"
            )
        if self.name == "browser-agent":
            return (
                "Demo research notes\n"
                "-------------------\n"
                f"Request: {excerpt or '(no request provided)'}\n"
                "- Finding 1 (simulated): the workflow receives a clear, scoped prompt.\n"
                "- Finding 2 (simulated): upstream output is passed to the next node.\n"
                "- Finding 3 (simulated): demo mode never makes external requests."
            )
        return (
            f"[demo:{self.name}] Simulated response without an LLM call.\n"
            f"Prompt: {excerpt or '(no prompt provided)'}"
        )

    def describe(self) -> Dict[str, Any]:
        return {
            "name": self.name,
            "system_prompt": self.system_prompt,
            "capabilities": self.capabilities,
            "mode": "demo",
        }
