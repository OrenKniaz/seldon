"""C1/C23: create and reopen the single Lead controller."""

from pathlib import Path

from . import gitwork
from .states import LEAD2_MODE, advance
from .store import RunRow, Store


class Run:
    def __new__(cls, *args, **kwargs):
        if cls is Run:
            from seldon.lead2.controller import FreshRun

            return object.__new__(FreshRun)
        return object.__new__(cls)

    def __init__(self, project, scratch, dream, setup, provider, user):
        self.project = Path(project)
        self.project.mkdir()
        Path(scratch).mkdir()
        self.store = Store(self.project)
        self._lease = self.store.claim_controller()
        self.provider, self.user = provider, user
        candidate = gitwork.init(self.project)
        with self.store.transaction():
            kickoff = self.store.record("kickoff", {"words": dream, "setup": setup, "mode": LEAD2_MODE})
            self.store.cursor(RunRow(kickoff=kickoff, scratch=str(Path(scratch).resolve()), candidate=candidate))
            advance(self.store, "start", kickoff)

    @classmethod
    def reopen(cls, project, provider, user):
        from seldon.lead2.controller import FreshRun

        project = Path(project)
        store = Store(project)
        if store.read(store.cursor().kickoff).get("mode") != LEAD2_MODE:
            store.close()
            raise ValueError("This run requires the earlier version that created it.")
        self = object.__new__(FreshRun)
        self.project, self.store = project, store
        self._lease = store.claim_controller()
        self.provider, self.user = provider, user
        return self

    def close(self):
        self.store.close()
        self._lease.close()
