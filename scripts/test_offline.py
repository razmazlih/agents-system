"""Select development checks or run an explicit full unittest lane."""

import argparse
import os
from pathlib import Path
import re
import sys
import unittest


ROOT = Path(__file__).resolve().parents[1]
# A class or method can override its module when existing files cover multiple lanes.
# Use names relative to the tests package, matching unittest's case IDs.
SELECTORS = {
    "unit": {
        "test_regression_shadow", "test_verification_schedule", "test_browser_schedule",
        "test_oci_setup", "test_verification_receipts", "test_oci_runner",
        "test_regression", "test_regression_evaluation", "test_regression_lifecycle",
        "test_web_builds.WebPolicyTests", "test_engineering_actions.WorkTests", "test_engineering_explore",
        "test_push_commits", "test_strategy_evolution.StrategyContractTests",
        "test_learning_protocol", "test_learning_receipts", "test_learning_cohorts",
        "test_case_proposals", "test_runtime_policy.RuntimeEligibilityTests",
        "test_adaptive_learning", "test_compose_local", "test_shared_postgres.ConnectionPolicyTests",
        "test_dynamic_workflow", "test_dynamic_families", "test_dynamic_system_cases", "test_dynamic_evaluation.GeneratorTests",
        "test_dynamic_evaluation.GradeTests", "test_dynamic_artifacts",
        "test_research_evidence", "test_verification", "test_exact_checks",
        "test_web_intent", "test_sports_research", "test_research_links",
        "test_bilingual_memory",
        "test_hardware_resources",
        "test_automation_triggers",
        "test_engine.ProfileTest",
        "test_execution_delivery.BrowserProtocolTests", "test_execution_observations",
        "test_browser_control_binding",
        "test_lab_evaluation.DatasetTests",
        "test_lab_proposals.FailureAnalysisTests",
        "test_memory_retrieval.EmbeddingSettingsTests",
        "test_offline_suites", "test_intelligence_eval", "test_local_runtime.RuntimeConfigurationTests",
        "test_development_lock", "test_development_profiles",
        "test_repository_edits", "test_repository_agent",
        "test_repository_workflow.IndependentInvoiceGradeTests",
        "test_validation_evidence", "test_acceptance_profile", "test_ci_real_model_smoke",
        "test_local_execution", "test_local_page_intent", "test_candidate_loop", "test_action_engine",
    },
    "integration": {
        "test_web_builds.AutoTests", "test_engineering_actions.AdaptiveChatTests", "test_engineering_learning",
        "test_research_workflow",
        "test_single_host", "test_shared_postgres", "test_runtime_policy", "test_local_learning",
        "test_learning_artifacts.RepairTests",
        "test_dynamic_conversation", "test_strategy_evolution.StrategyExperimentTests",
        "test_dynamic_evaluation", "test_dynamic_live",
        "test_commit_checks",
        "test_research_privacy",
        "test_chat_research", "test_research_traversal",
        "test_capability_workflows", "test_memory_patterns", "test_skill_acceptance", "test_skills",
        "test_app_package", "test_app_runtime", "test_managed_model_proof", "test_app_schema", "test_app_server",
        "test_application_approvals", "test_application_workflow", "test_managed_acceptance",
        "test_execution_strength", "test_adaptive", "test_api", "test_archive", "test_automation_state",
        "test_automation_webhooks", "test_automations_api", "test_benchmark",
        "test_broker_admission", "test_compose_state", "test_conversation_runs",
        "test_engine", "test_engineering", "test_engineering_revisions", "test_evaluate", "test_execution_delivery",
        "test_execution_sandbox", "test_execution_workspace", "test_extensions",
        "test_history", "test_ingress", "test_integration_providers",
        "test_integrations", "test_lab_evaluation", "test_lab_handoff",
        "test_lab_maintenance", "test_lab_proposals", "test_lab_release",
        "test_lab_general", "test_lab_config_release", "test_lab_config_experiments", "test_lab_engineering",
        "test_lab_research_assessment", "test_lab_observations", "test_lab_model_policy", "test_lab_lessons",
        "test_lab_reviews", "test_lab_workspace", "test_mcp", "test_memory",
        "test_memory_ingestion", "test_memory_retrieval", "test_model_admin",
        "test_models", "test_model_stream", "test_adaptive_gateway", "test_route_decisions",
        "test_project_memory", "test_recipes", "test_server_host",
        "test_development_cache", "test_development_sandbox", "test_development_acceptance",
        "test_development_environment", "test_repository_agent.DevelopmentApprovalResumeTests",
        "test_repository_workflow", "test_repository_checks", "test_repository_adoption",
        "test_setup", "test_tools", "test_validation_inputs",
        "test_local_runtime.RuntimeLifecycleTests",
        "test_system_archive", "test_website_acceptance", "test_auto_delivery_acceptance",
        "test_relay_next_acceptance", "test_relay_next_page", "test_relay_next_repository",
        "test_relay_next_cancellation", "test_relay_next_recovery", "test_relay_next_state", "test_private_service.PrivateServicePolicyTests",
    },
    "container": {
        "test_web_builds.WebOCITests",
        "test_lab_workspace.WorkspaceTests.test_actual_isolated_retrieval",
        "test_memory_ingestion.OCIParserAcceptance",
        "test_learning_artifacts.IsolatedRepairTests",
        "test_dynamic_artifacts.DynamicArtifactTests.test_real_loopback_observer_and_candidate_uid",
        "test_dynamic_artifacts.DynamicArtifactTests.test_real_app_browser_and_persistence",
        "test_dynamic_artifacts.DynamicArtifactTests.test_real_isolated_repair_rejects_unfixed_starter",
        "test_private_service.PrivateServiceOCITests", "test_execution_delivery.PreviewBrowserOCITests",
    },
}


def cases(suite):
    for item in suite:
        if isinstance(item, unittest.TestSuite):
            yield from cases(item)
        else:
            yield item


def partition(suite, selectors):
    by_selector = {}
    lanes = {name: unittest.TestSuite() for name in selectors}
    for lane, names in selectors.items():
        for name in names:
            if name in by_selector:
                raise ValueError(f"Duplicate lane assignment for {name}")
            by_selector[name] = lane
    seen = set()
    used = set()
    for case in cases(suite):
        name = case.id().removeprefix("tests.")
        if name in seen:
            raise ValueError(f"Duplicate discovered test {name}")
        seen.add(name)
        selector = name
        while selector and selector not in by_selector:
            selector = selector.rpartition(".")[0]
        if not selector:
            raise ValueError(f"Unclassified test {name}")
        used.add(selector)
        lanes[by_selector[selector]].addTest(case)
    stale = by_selector.keys() - used
    if stale:
        raise ValueError("Selectors matched no tests: " + ", ".join(sorted(stale)))
    if any(lane.countTestCases() == 0 for lane in lanes.values()):
        raise ValueError("An empty test lane cannot pass")
    return lanes


def discover_lanes():
    loader = unittest.TestLoader()
    suite = loader.discover(str(ROOT / "tests"), top_level_dir=str(ROOT))
    # Component suites may be namespace packages that unittest.discover silently
    # excludes. Enroll them alongside the top-level tests without importing the CLI.
    extra_paths = sorted((ROOT / "ops").glob("*/tests/test*.py"))
    for path in extra_paths:
        suite.addTests(loader.loadTestsFromName(".".join(path.relative_to(ROOT).with_suffix("").parts)))
    if loader.errors:
        raise ValueError("\n".join(loader.errors))
    # unittest silently ignores unpackaged subdirectories and modules with no cases.
    modules = {case.__class__.__module__ for case in cases(suite)}
    for path in [*sorted((ROOT / "tests").rglob("test*.py")), *extra_paths]:
        if ".".join(path.relative_to(ROOT).with_suffix("").parts) not in modules:
            raise ValueError(f"No unittest cases discovered in {path.relative_to(ROOT)}")
    # New modules enter the stricter disposable integration environment until
    # explicitly classified. Never silently drop a test or override an OCI selector.
    selectors = {lane: names.copy() for lane, names in SELECTORS.items()}
    known = set.union(*selectors.values())
    for module in modules:
        name = module.removeprefix("tests.")
        if not any(key == name or key.startswith(name + ".") for key in known):
            selectors["integration"].add(name)
    return partition(suite, selectors)


def main(argv=None):
    args = sys.argv[1:] if argv is None else argv
    adaptive = {"run", "plan", "full", "shadow", "watch", "registry", "audit", "incident"}
    if not args or args[0] in adaptive or args[0].partition("=")[0] in {"--base", "--output"}:
        from scripts.regression.__main__ import main as feedback
        return feedback(args)
    parser = argparse.ArgumentParser(
        description=__doc__, epilog="Without a lane, select by impact. For adaptive options use run --help.")
    parser.add_argument("lane", choices=[*SELECTORS, "all"],
                        help="all runs both offline lanes; container requires two pinned local image IDs")
    parser.add_argument("--with-postgres", action="store_true",
                        help="Run integration against a freshly initialized local PostgreSQL")
    args = parser.parse_args(argv)
    if args.with_postgres:
        if args.lane not in {"all", "integration"}:
            parser.error("--with-postgres requires integration or all")
        from scripts.postgres_test_database import main as run_with_postgres
        return run_with_postgres([sys.executable, "-m", "scripts.test_offline", args.lane])
    if args.lane == "container":
        for variable in ("RELAY_LAB_TEST_IMAGE", "RELAY_TEST_PARSER_IMAGE", "RELAY_DYNAMIC_TEST_IMAGE"):
            if not re.fullmatch(r"sha256:[0-9a-f]{64}", os.environ.get(variable, "")):
                parser.exit(2, f"Set {variable} to the full SHA-256 ID of an installed image.\n")
    try:
        lanes = discover_lanes()
    except ValueError as error:
        parser.exit(2, f"{error}\n")
    names = ("unit", "integration") if args.lane == "all" else (args.lane,)
    expected = sum(lanes[name].countTestCases() for name in names)
    def run(suite):
        if args.lane == "container":
            from scripts.regression.oci import run as run_oci
            return run_oci(suite)
        if args.lane == "all":
            return unittest.TextTestRunner(verbosity=2).run(suite)
        from scripts.regression.verification import run_offline
        return run_offline(suite, args.lane)

    if destination := os.environ.get("RELAY_SHADOW_REPORT"):
        from scripts.regression.shadow import observe
        result = observe(lanes, names, destination, run=run)
    else:
        result = run(unittest.TestSuite(lanes[name] for name in names))
    return 0 if (result.wasSuccessful() and result.testsRun == expected > 0
                 and not result.skipped and not result.expectedFailures) else 1


if __name__ == "__main__":
    sys.exit(main())
