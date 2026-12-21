"""Explicit, local research binding of the JM holding rules to a fixed physical universe."""
from contextlib import contextmanager
from contextvars import ContextVar
import re

_active = ContextVar("subing_transfer_contracts", default=frozenset())


@contextmanager
def v5_holding_study(product, contracts):
    keys = frozenset(contracts)
    years = '34' if product in ('jm','cj','fg','i','ma','oi','sa','ta','ur','v') else '3456'
    if product not in ('jm','cj','fg','i','ma','oi','sa','ta','ur','v','ap','c','cf','j','lc','lh',
                       'm','p','pk','pp','ps','sh','si','sm','sr') or not keys or not all(
        re.fullmatch(product.upper() + r'2[' + years + r'](?:0[1-9]|1[0-2])', c) for c in keys
    ):
        raise ValueError("SUBING_TRANSFER_SCOPE")
    token = _active.set(frozenset((product, c) for c in keys))
    try:
        yield
    finally:
        _active.reset(token)


def jm_holding_rules(product, contract):
    return product == 'jm' or (product, contract) in _active.get()


def transfer_manager(base):
    """Use the frozen holding model's product selector only within its pure functions.

    The selector chooses the JM decision rules. Physical contracts, prices, clocks and
    receipt IDs never change. All account-facing objects retain the traded product.
    """
    from dataclasses import replace

    def select(state, product):
        pending, held = state.pending_entry, state.exit_state
        return replace(state, product=product,
                       pending_entry=replace(pending, product=product) if pending else None,
                       exit_state=replace(held, product=product) if held else None)

    class TransferManager(base):
        def _bind(self, state):
            if ((state.product, state.contract) != (self.product, self.contract)
                    or not jm_holding_rules(self.product, self.contract)
                    or state.pending_entry and (state.pending_entry.product, state.pending_entry.contract)
                    != (self.product, self.contract)):
                raise ValueError('HOLDING_TRANSFER_IDENTITY')
            return select(state, 'jm')

        def _apply_long_fill(self, state, fill):
            updated = super()._apply_long_fill(self._bind(state), fill)
            return select(updated, self.product)

        def _start_short(self, position, fill):
            scoped = replace(position, decision=self._bind(position.decision))
            cursor = super()._start_short(scoped, fill)
            return replace(cursor, position=replace(cursor.position, decision=select(cursor.position.decision, self.product)))

        def _decide_long(self, state, frame, *args):
            if (frame.entry or frame.upper or frame.approval or frame.exit is None
                    or (frame.exit.product, frame.exit.contract) != (self.product, self.contract)):
                raise ValueError('HOLDING_TRANSFER_FRAME')
            scoped = replace(frame, exit=replace(frame.exit, product='jm'))
            step = super()._decide_long(self._bind(state), scoped, *args)
            return replace(step, state=select(step.state, self.product))

    return TransferManager
