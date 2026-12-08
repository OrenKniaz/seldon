"""C14/C26: run an independent check against the current candidate."""

from . import checker_execution as checks


def register_run_check(tool, store, attempt, session, verify):
    @tool
    def run_check(test_file: str) -> dict:
        """Run a saved checks/walk .cjs file on a clean candidate and return its assertion receipt."""
        name = checks.filename(test_file)
        verify(name)
        candidate = session["candidate"]
        suite = checks.capture(session["workspace"], candidate, name)
        ref = checks.execute(store, attempt, session, suite, candidate, name)
        output = checks.output_receipt(store, store.read(ref))
        return dict(output_ref=ref, assertions=output.get("assertions", {}), reason=output.get("reason", ""),
                    artifacts=output.get("artifacts", []), evidence_dir=output.get("evidenceDir"))
