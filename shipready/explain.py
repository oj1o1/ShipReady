"""Turn findings into one plain-English sentence for the builder.

The builder can't read a stack trace, so every message says what could go
wrong, in everyday words, and what happens next. IT gets the technical detail.
"""

from __future__ import annotations

from .scan import Finding

BUILDER = {
    "SR001": "A {kind} is written into the code, so anyone who sees the code could use it. "
             "I moved it into the company vault; the app now reads it safely.",
    "SR002": "Anyone who finds the link can open this app, because it has no sign-in. "
             "I added company sign-in, so only the people you share it with can get in.",
    "SR003": "The app talks to an AI model directly with its own key. "
             "I routed it through the company AI gateway, which holds the key and tracks cost.",
    "SR004": "A search box could be used to read or change data it shouldn't, because the query "
             "is built by pasting text together. I rewrote the query the safe way.",
    "SR005": "The app runs in a test mode that would let strangers see its code and run commands. "
             "I turned that off.",
    "SR006": "The app uses an old version of {package} with a known security hole. "
             "I updated it to {fixed}.",
    "SR007": "The platform had no way to tell if the app is alive. I added a health check.",
    "SR008": "The app saves a file to one person's computer ({path}), which won't exist once "
             "the app runs for the team.",
    "SR000": "One file has a syntax error, so I couldn't check it. Ask your AI agent to fix it.",
}

NEEDS_PERSON = "To finish: {reason}"


def for_builder(f: Finding, fixed: bool = True, reason: str = "") -> str:
    text = BUILDER.get(f.rule, f.message)
    try:
        text = text.format(kind=f.meta.get("kind", "secret"),
                           package=f.meta.get("package", "a library"),
                           fixed=f.meta.get("fixed", "a safe version"),
                           path=f.message.split(": ", 1)[-1])
    except (KeyError, IndexError):
        pass
    if not fixed:
        first = text.split(". ")[0].rstrip(".") + "."
        return first + " " + NEEDS_PERSON.format(reason=reason or "I couldn't fix it automatically.")
    return text


def for_it(f: Finding) -> str:
    return f"[{f.severity.upper()}] {f.rule} {f.file}:{f.line} {f.message}"
