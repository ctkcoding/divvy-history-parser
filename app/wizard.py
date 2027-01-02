"""Session-tracked wizard navigation for the local Bikeshare History app.

The wizard replaces the flat tab navigation with a guided one-step-at-a-time
flow: Upload → Fix data (ride cards and station locations) → Explore (map plus
Rides/Routes/Aliases sub-views) → Cost. Visited steps are tracked in the Flask
session (signed cookie); gating is lenient — locked steps are disabled in the
stepper UI, but their URLs still work and mark the step as visited.

Patterns and Review are hidden from the wizard for now (their routes stay
alive but unlinked); a TBD note on the Cost page explains that enabling them
is to be determined. A first-visit intro modal on the Upload page is tracked
with its own session key so "Start over" does not resurface it.
"""

from __future__ import annotations

from flask import request, session, url_for

SESSION_KEY = "wizard_visited"
INTRO_KEY = "wizard_intro_seen"

# Ordered wizard steps. Each step owns one or more Flask endpoints; the old
# standalone pages (/rides, /routes, /aliases, /map, /issues) remain as
# redirect shims owned by their successor step.
WIZARD_STEPS: list[dict] = [
    {
        "key": "upload",
        "label": "Upload",
        "endpoints": (
            "index",
            "upload_page",
        ),
        "url": "index",
    },
    {
        "key": "fix",
        "label": "Fix data",
        "endpoints": (
            "fix_page",
            "issues_page",
            "issue_clean",
            "issue_discard",
            "station_location_override",
            "station_location_lookup",
            "geocode_pack_download",
            "fix_geocoder_retry",
        ),
        "url": "fix_page",
    },
    {
        "key": "explore",
        "label": "Explore",
        "endpoints": (
            "explore_page",
            "rides_page",
            "routes_page",
            "aliases_page",
            "map_page",
            "aliases_create",
            "alias_rename",
            "alias_delete",
            "alias_assign",
            "alias_reassign",
            "alias_unassign",
            "alias_mapping_confirm",
            "routes_pivot",
            "map_toggle",
        ),
        "url": "explore_page",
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
    """Clear all wizard progress (Start over). The intro flag is kept."""
    session.pop(SESSION_KEY, None)


def intro_seen() -> bool:
    """True when the user has dismissed the Upload-page intro modal."""
    return bool(session.get(INTRO_KEY))


def mark_intro_seen() -> None:
    """Record that the intro modal has been dismissed."""
    session[INTRO_KEY] = True


def wizard_context(current_endpoint: str | None) -> dict:
    """Build the wizard payload injected into every rendered template.

    ``steps`` is the ordered step list with per-step state (``current``,
    ``visited``, or ``locked``); ``back_url``/``next`` drive the wizard bars
    (top stepper row and bottom bar).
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
    }


def register(app) -> None:
    """Wire the wizard into a Flask app: visited-marking hook + template context."""

    @app.before_request
    def _mark_current_step():
        mark_visited(step_for_endpoint(request.endpoint))

    @app.context_processor
    def _inject_wizard():
        return {"wizard": wizard_context(request.endpoint)}
