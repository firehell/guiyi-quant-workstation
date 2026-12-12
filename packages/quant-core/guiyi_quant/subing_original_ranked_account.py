"""Offline account variant. Preserve admission order when executable prices change."""

from .subing_original.account import EXECUTION_VERSION, OriginalAccount


VERSION = EXECUTION_VERSION + '_admission_order_v1'


class RankedAccount(OriginalAccount):
    """Use order of admission, including after replay. Never reorder protective exits."""

    def _submit_openings(self, command):
        # Admission sends one approved request per command. A set of requests
        # without a recorded order cannot be turned into an implicit ranking.
        if len(command.requests) != 1:
            raise ValueError('ORIGINAL_RANKED_SINGLE_ADMISSION_REQUIRED')
        super()._submit_openings(command)

    def _minute_batch(self, rows):
        self._current_rows = {item.execution.bar.physical_contract: item for item in rows}
        try:
            super()._minute_batch(rows)
        finally:
            self._current_rows = None

    def _try_open(self, row, received):
        # Called by the parent once per row AFTER risk and every close. Drain
        # the eligible subset once, in the order of immutable submit commands.
        # Requests not trading on this clock remain queued in place.
        current, self._current_rows = self._current_rows, None
        if current is not None:
            for contract in tuple(self.pending_opens):
                if contract in current:
                    super()._try_open(current[contract], received)
