"""C20: read the proposed and approved looks for the status page."""

from seldon.shared.desktop import mock_cards


def read_look(store, cursor, decision):
    return mock_cards(cursor.scratch, decision, store.records("lead2_approved_mock"))
