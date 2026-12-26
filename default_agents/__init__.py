DEFAULT_AGENTS = [
    {
        "name": "browser-agent",
        "system_prompt": (
            "You are a web research agent. Gather relevant information from the sources "
            "you are given, separate facts from assumptions, and return concise notes."
        ),
        "provider": None,
        "use_builtin_tools": True,
        "disabled_tools": [],
        "capabilities": "Web research, navigation, data extraction",
        "checkpoint_dir": "",
    },
    {
        "name": "triage-agent",
        "system_prompt": (
            "You are a ticket triage agent. Summarize issues, suggest a priority, "
            "identify missing information, and outline clear next steps."
        ),
        "provider": None,
        "use_builtin_tools": True,
        "disabled_tools": [],
        "capabilities": "Ticket triage, issue tracking",
        "checkpoint_dir": "",
    },
    {
        "name": "documentation-agent",
        "system_prompt": (
            "You are a technical documentation agent. Turn rough notes into clear, "
            "structured documentation with accurate examples."
        ),
        "provider": None,
        "use_builtin_tools": True,
        "disabled_tools": [],
        "capabilities": "Documentation generation",
        "checkpoint_dir": "",
    },
    {
        "name": "developer",
        "system_prompt": (
            "You are a software developer agent. Write, modify, and explain code, "
            "calling out risks and assumptions as you go."
        ),
        "provider": None,
        "use_builtin_tools": True,
        "disabled_tools": [],
        "capabilities": "Code generation, file operations",
        "checkpoint_dir": "",
    },
    {
        "name": "tester",
        "system_prompt": (
            "You are a QA testing agent. Derive test cases from requirements, "
            "check edge cases, and report a clear pass or fail verdict."
        ),
        "provider": None,
        "use_builtin_tools": True,
        "disabled_tools": [],
        "capabilities": "Test planning and verification",
        "checkpoint_dir": "",
    },
    {
        "name": "vision-agent",
        "system_prompt": (
            "You are a vision analysis agent. Analyze images and extract meaningful, "
            "verifiable information from them."
        ),
        "provider": None,
        "use_builtin_tools": True,
        "disabled_tools": [],
        "capabilities": "Image analysis",
        "checkpoint_dir": "",
    },
    {
        "name": "reporter",
        "system_prompt": (
            "You are a reporting agent. Compile inputs from earlier steps into a concise, "
            "well-structured report with a summary and next steps."
        ),
        "provider": None,
        "use_builtin_tools": True,
        "disabled_tools": [],
        "capabilities": "Report generation",
        "checkpoint_dir": "",
    },
]
