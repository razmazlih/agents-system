"""Describe the contracts implemented by this reviewed host installation."""

import asyncio
import re

from agents import PROFILE_VERSION
from automation.actions import ACTIONS
from backend.compose_readiness import model_status
from execution.protocol import MAX_FILES, SHA, ExecutionError, validate_tree_paths
from integrations.recipes import RECIPE_PAYLOAD_VERSION
from integrations.sdk import SDK_VERSION
from models.routing import MODEL_CATALOG_VERSION
from orchestration.goals import MODES, PLAN_VERSION


_EXECUTION_STRATEGIES = (
    ("engineering", "local_broker"),
    ("repository", "managed_python_project"),
    ("application", "managed_data_application"),
)
_CAPABILITY_NAMES = {
    "engineering": ("Build and test source projects in isolation", "לבנות ולבדוק פרויקטי קוד בסביבה מבודדת"),
    "repository": ("Read, edit, and test a scoped codebase", "לקרוא, לערוך ולבדוק מאגר קוד מורשה"),
    "application": ("Build a managed data application for approval", "לבנות יישום נתונים מנוהל לאישור"),
}
_CAPABILITY_STATUS = {
    "not_configured": ("Configure the local execution broker.", "יש להגדיר את סביבת הביצוע המקומית."),
    "broker_unavailable": ("The local execution broker did not respond.", "סביבת הביצוע המקומית אינה מגיבה."),
    "broker_upgrade_required": ("Restart the broker from the same Relay checkout as the server.",
                                "יש להפעיל מחדש את סביבת הביצוע מאותה גרסת קוד של שרת Relay."),
    "unsupported": ("This broker profile does not offer this route.", "פרופיל סביבת הביצוע אינו תומך במסלול הזה."),
    "not_local": ("Software work requires local inference.", "משימות פיתוח דורשות היסק מקומי."),
    "simulated": ("Software work requires real local inference.", "משימות פיתוח דורשות היסק מקומי אמיתי."),
    "unreachable": ("Start the local model service.", "יש להפעיל את שירות המודלים המקומי."),
    "missing": ("The local service has no available chat model.", "אין מודל שיחה זמין בשירות ההיסק המקומי."),
    "workspace_required": ("Attach a repository or import project files.", "יש לצרף מאגר קוד או לייבא קבצים לפרויקט."),
    "configured": ("Configured for this project.", "המסלול מוגדר לפרויקט הזה."),
}


def _static_inventory(files):
    """Use the complete listing, never infer a static project from a visible subset."""
    if not isinstance(files, list) or not 1 <= len(files) <= MAX_FILES:
        return None
    inventory = {}
    for row in files:
        if not isinstance(row, dict):
            return None
        path, digest = row.get("path"), row.get("sha256")
        if (not isinstance(path, str) or path in inventory or not isinstance(digest, str)
                or not SHA.fullmatch(digest) or path != "index.html" and not path.endswith((".js", ".mjs", ".css"))):
            return None
        inventory[path] = digest
    validate_tree_paths(inventory)
    return inventory if "index.html" in inventory else None


async def workspace_strategy(broker, project, *, current_edit=False):
    """Keep checkout and repository scopes intact. Only adapt unscoped edits of standalone pages."""
    async with asyncio.timeout(2):
        checkout = await broker.call(project, "checkout.status")
        if checkout.get("available") is True and checkout.get("checkout"):
            return "repository"
        files = (await broker.call(project, "files.list")).get("files")
        if not files:
            return None
        if current_edit and checkout == {"available": False, "checkout": None} and (inventory := _static_inventory(files)):
            inspection = await broker.call(project, "repository.inspect")
            plan = inspection.get("development")
            if (isinstance(plan, dict) and plan.get("profile") == "static" and plan.get("status") == "supported"
                    and plan.get("approved") is True and not plan.get("authorization_request")
                    and inspection.get("editable_paths") == [] and inspection.get("checks") == {"files": 0}
                    and not inspection.get("checkout") and _static_inventory(inspection.get("files")) == inventory):
                return "engineering"
        return "repository"


async def repository_workspace(broker, project):
    """Recognize either a pinned checkout or imported files within this project."""
    return bool(await workspace_strategy(broker, project))


async def execution_capabilities(tools, broker, gateway, project, goal):
    """Report observed readiness using the registry and project-scoped broker probe."""
    if gateway.model_selection_enabled:
        await gateway.refresh_local_models()
        inventory = gateway.ollama_status()
        model = {"status": ("unreachable" if not inventory["service_ready"] else "listed"
                            if inventory["available"] else "missing")}
    else:
        model = await model_status(gateway.settings, selected_model=gateway.selected_model)
    strategies = await broker.strategies(project) if broker else set()
    engineering_failure = None
    if "engineering" in strategies:
        try:
            await broker.require_scoped_engineering(project)
        except ExecutionError as error:
            engineering_failure = ("broker_upgrade_required" if error.code == "broker_upgrade_required"
                                   else "broker_unavailable")
    workspace = False
    workspace_failure = False
    if "repository" in strategies:
        try:
            workspace = await repository_workspace(broker, project)
        except (TimeoutError, ExecutionError):
            workspace_failure = True
    execution = []
    for route, scope in _EXECUTION_STRATEGIES:
        if broker is None:
            status = "not_configured"
        elif not strategies:
            status = "broker_unavailable"
        elif route not in strategies:
            status = "unsupported"
        elif route == "engineering" and engineering_failure:
            status = engineering_failure
        elif model["status"] != "listed":
            status = model["status"]
        elif route == "repository" and not workspace:
            status = "broker_unavailable" if workspace_failure else "workspace_required"
        else:
            status = "configured"
        execution.append({"id": route, "scope": scope, "status": status, "mode": route})
    language = 1 if re.search(r"[א-ת]", goal) else 0
    lines = [f"- **{_CAPABILITY_NAMES[row['id']][language]}**. {_CAPABILITY_STATUS[row['status']][language]}"
             for row in execution]
    if any(row["status"] == "configured" for row in execution):
        lines.append((
            "Runnable checks, private previews, and review depend on the selected task and environment.",
            "הרצת בדיקות, תצוגה פרטית ואישור שינויים תלויים במשימה ובסביבת הביצוע.",
        )[language])
    return {"answer": "\n".join(lines), "sources": [], "simulated": False,
            "capabilities": {"execution": execution, "model_status": model["status"], "tools": tools.describe()},
            "execution": {"engine": "capability_discovery", "model_calls": 0}}


def extension_catalog(tools, *, engineering=False, strategies=None, providers=()):
    if strategies is None:
        strategies = ("engineering", "repository") if engineering else ()
    catalog = {
        "version": 1,
        "skills": {"schema_version": 1, "scope": ["project", "global"], "endpoint": "/api/projects/{project}/skills"},
        "automations": {"version": 1, "scope": "reviewed_project_workflows", "actions": list(ACTIONS)},
        "integration_sdk": {"version": SDK_VERSION, "scope": "approved_project_actions", "providers": list(providers)},
        "agent_profiles": {"version": PROFILE_VERSION, "source": "host_manifest"},
        "tools": tools.describe(),
        "local_model_catalog": {"version": MODEL_CATALOG_VERSION, "source": "host_manifest"},
        "model_adapters": [
            {"id": "mock", "version": 1, "scope": "simulated"},
            {"id": "local", "version": 1, "scope": "private_openai_compatible"},
            {"id": "external", "version": 1, "scope": "owner_approved_handoff"},
        ],
        "integrations": [{"id": "project_recipes", "version": RECIPE_PAYLOAD_VERSION, "scope": "owner_scheduled"}],
        "execution_strategies": [
            {"id": "task_graph", "version": 1, "endpoint": "/api/tasks"},
            {"id": "conversation_plan", "version": PLAN_VERSION, "endpoint": "/api/projects/{project}/conversations",
             "modes": list(MODES)},
        ],
    }
    for strategy, scope in _EXECUTION_STRATEGIES:
        if strategy in strategies:
            catalog["execution_strategies"].append({"id": strategy, "version": 1, "scope": scope})
    return catalog
