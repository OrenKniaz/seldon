"""C8/C23: advance through the fresh Lead state transitions."""

from functools import partial

from seldon.shared.states import LEAD2_RUN
from seldon.shared.states import advance as advance_run

advance = partial(advance_run, transitions=LEAD2_RUN)
