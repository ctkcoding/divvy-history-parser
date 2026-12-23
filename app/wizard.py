"""Session-tracked wizard navigation for the local Divvy history app.

The wizard replaces the flat tab navigation with a guided one-step-at-a-time
flow: Upload → Issues → Rides → Aliases → Routes → Patterns → Review → Cost.
Visited steps are tracked in the Flask session (signed cookie); gating is
lenient — locked steps are disabled in the stepper UI, but their URLs still
work and mark the step as visited. The Map page is an auxiliary utility that
stays available from any step and is not part of the stepper.
"""

from __future__ import annotations

from flask import request, session, url_for

SESSION_KEY = "wizard_visited"

# Ordered wizard steps. Each step owns one or more Flask endpoints, mirroring
# the endpoint groupings base.html used to hardcode for tab highlighting.
WIZARD_STEPS: list[dict] = [
    {
        "key": "upload",
        "label": "Upload",
        "endpoints": ("index", "upload_page"),
        "url": "index",
    },
    {
        "key": "issues",
        "label": "Issues",
        "endpoints": ("issues_page", "issue_clean", "issue_discard"),
        "url": "issues_page",
    },
    {
        "key": "rides",
        "label": "Rides",
        "endpoints": ("rides_page",),
        "url": "rides_page",
    },
    {
        "key": "aliases",
        "label": "Aliases",
        "endpoints": (
            "aliases_page",
            "aliases_create",
            "alias_rename",
            "alias_delete",
            "alias_assign",
            "alias_reassign",
            "alias_unassign",
            "alias_mapping_confirm",
        ),
        "url": "aliases_page",
    },
    {
        "key": "routes",
        "label": "Routes",
        "endpoints": ("routes_page", "routes_pivot"),
        "url": "routes_page",
    },
    {
        "key": "patterns",
        "label": "Patterns",
        "endpoints": ("patterns_page",),
        "url": "patterns_page",
    },
    {
        "key": "review",
        "label": "Review",
        "endpoints": ("review_page", "review_strike", "review_undo"),
        "url": "review_page",
    },
    {
        "key": "cost",
        "label": "Cost",
        "endpoints": ("cost_page",),
        "url": "cost_page",
    },
]

STEP_INDEX = {step["key"]: index for index, step in enumerate(WIZARD_STEPS)}
ENDPOINT_TO_STEP = {
    endpoint: step["key"]
    for step in WIZARD_STEPS
    for endpoint in step["endpoints"]
}


def step_for_endpoint(endpoint: str | None) -> str | None:
    """Return the wizard step key owning a Flask endpoint, or None."""
    if endpoint is None:
        return None
    return ENDPOINT_TO_STEP.get(endpoint)


def visited_steps() -> list[str]:
    """Return the visited step keys recorded in the session."""
    visited = session.get(SESSION_KEY)
    if not isinstance(visited, list):
        return []
    return [key for key in visited if key in STEP_INDEX]


def mark_visited(step_key: str | None) -> None:
    """Record a step as visited in the session (idempotent; no-op for None)."""
    if step_key is None or step_key not in STEP_INDEX:
        return
    visited = visited_steps()
    if step_key not in visited:
        visited.append(step_key)
        session[SESSION_KEY] = visited


def reset_progress() -> None:
    """Clear all wizard progress (Start over)."""
    session.pop(SESSION_KEY, None)


def wizard_context(current_endpoint: str | None) -> dict:
    """Build the wizard payload injected into every rendered template.

    ``steps`` is the ordered step list with per-step state (``current``,
    ``visited``, or ``locked``); ``back_url``/``next`` drive the wizard bar;
    ``map_url`` is the auxiliary Map page that stays available everywhere.
    """
    current_key = step_for_endpoint(current_endpoint)
    visited = set(visited_steps())

    steps = []
    for number, step in enumerate(WIZARD_STEPS, start=1):
        key = step["key"]
        if current_key == key:
            state = "current"
        elif key in visited:
            state = "visited"
        else:
            state = "locked"
        steps.append(
            {
                "key": key,
                "label": step["label"],
                "number": number,
                "url": url_for(step["url"]),
                "state": state,
            }
        )

    back_url = None
    next_step = None
    if current_key is not None:
        index = STEP_INDEX[current_key]
        if index > 0:
            back_url = url_for(WIZARD_STEPS[index - 1]["url"])
        if index < len(WIZARD_STEPS) - 1:
            following = WIZARD_STEPS[index + 1]
            next_step = {"label": following["label"], "url": url_for(following["url"])}

    return {
        "steps": steps,
        "current_key": current_key,
        "back_url": back_url,
        "next": next_step,
        "is_last": current_key == WIZARD_STEPS[-1]["key"],
        "map_url": url_for("map_page"),
    }


def register(app) -> None:
    """Wire the wizard into a Flask app: visited-marking hook + template context."""

    @app.before_request
    def _mark_current_step():
        mark_visited(step_for_endpoint(request.endpoint))

    @app.context_processor
    def _inject_wizard():
        return {"wizard": wizard_context(request.endpoint)}
