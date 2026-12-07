from . import models
from . import wizard
from . import controllers


def uninstall_hook(env):
    """Uninstalling removes the app's tables with everything in them. The built-in document types are removed
    just before that, and the database refuses while documents still point at them: harmless, but it fills the
    server log with error lines. Emptying the documents first (their requests, delivery log and codes follow)
    gives a clean uninstall with the same result."""
    env.cr.execute("SELECT to_regclass('policy_document')")
    if env.cr.fetchone()[0]:
        env.cr.execute("DELETE FROM policy_document")
