"""Build pre-learning SQLite fixtures from a disposable populated workbench.

Earlier schema tests then remove their own version-specific columns. Production
migrations always run forward, and check_schema independently verifies the fixture.
"""


def before_project_revisions(connection):
    connection.execute("DROP TABLE project_revisions")
    connection.execute("PRAGMA user_version=18")


def before_local_learning(connection):
    before_project_revisions(connection)
    for table in ("local_case_proposals", "local_runtime_policies", "local_learning_steps", "local_experiments", "local_learning_settings"):
        connection.execute(f"DROP TABLE {table}")
    connection.execute("PRAGMA user_version=17")
