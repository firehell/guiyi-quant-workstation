"""Read the existing formal completed stream for the single SuBing pilot product."""

from datetime import UTC, datetime, timedelta
import re

from sqlalchemy import create_engine

from app.db.url import normalize_database_url
from app.subing_model.pipeline import SH, bar as decode_bar
from app.subing_model.worker import settings_and_redis
from app.subing_portfolio_journal import (
    PreparedObservation,
    SCHEDULE_FIELDS,
    encode_minute,
    stamp,
)
from app.subing_portfolio_supervision import refresh_facts
from app.subing_portfolio_worker import (
    completed_stream,
    prepare_day,
    read_completed,
    registered_facts,
)
from guiyi_quant.subing_decision import _wire
from subing_simnow import PRODUCT, PilotError


class MarketDay:
    def __init__(self, day):
        settings, redis = settings_and_redis()
        dsn = normalize_database_url(settings["DATABASE_URL"])
        sql = create_engine(dsn, connect_args={"connect_timeout": 5})
        try:
            self.contexts, factors = prepare_day(settings, sql, day, (PRODUCT,))
        finally:
            sql.dispose()
        self.stream = completed_stream(settings, redis, dsn)
        self.day = day
        self.context, self.factor = self.contexts[PRODUCT], factors[PRODUCT]
        self.contract = self.context["contract"]
        if not re.fullmatch(r"JM[0-9]{4}", self.contract):
            raise PilotError("SUBING_SIMNOW_PHYSICAL_CONTRACT_UNPROVEN")
        self.rows, self.cursor = {}, "0-0"
        self.ends = {
            frequency: {stamp(raw) for raw in self.context[f"expected_{frequency}"]}
            for frequency in ("60m", "30m", "1m")
        }
        self.minutes = sorted(self.ends["1m"])
        self.index = 0
        self.facts = None

    def active(self, now):
        return any(
            stamp(start) <= now < stamp(end) for start, end in self.context["sessions"]
        )

    def poll(self, now, after, registry, *, capture=False):
        fresh, self.cursor = read_completed(
            self.stream, self.day, self.contexts, self.cursor
        )
        if (
            fresh.keys() & self.rows.keys()
            or self.index
            and any(at <= self.minutes[self.index - 1] for at, _, _ in fresh)
        ):
            raise PilotError("SUBING_SIMNOW_COMPLETED_CONFLICT")
        self.rows.update(fresh)
        for end in self.minutes[self.index :]:
            if end > now:
                return
            keys = [
                (end, PRODUCT, frequency)
                for frequency in self.ends
                if end in self.ends[frequency]
            ]
            if any(key not in self.rows for key in keys):
                if now - end > timedelta(minutes=2):
                    raise PilotError("SUBING_SIMNOW_COMPLETED_GAP")
                return
            if any(self.rows[key].confirmed_at > now for key in keys):
                raise PilotError("SUBING_SIMNOW_COMPLETED_FROM_FUTURE")
            if end > after and self.facts is None:
                if capture:
                    refresh_facts(registry, self.day, self.contexts, now)
                    now = datetime.now(UTC)
                self.facts = registered_facts(
                    registry, self.day, self.contexts, now, observations=self.rows
                )[PRODUCT]
            originals = {key[-1]: self.rows[key].observation_id for key in keys}
            for key in keys:
                event = self.rows.pop(key)
                item = decode_bar(event.data)
                frequency = key[-1]
                if frequency != "1m":
                    self.factor.step(frequency, item)
            self.index += 1
            if end <= after:
                continue
            local = end.astimezone(SH)
            technical = self.factor.observation(
                item,
                local.date() == self.day and (local.hour, local.minute) >= (14, 50),
            )
            structure = _wire(
                dict(
                    self.factor.structure_point or {},
                    hourly=self.factor.hourly,
                    base_regime=self.factor.frame["regime"],
                )
            )
            proof = encode_minute(
                PRODUCT,
                PreparedObservation(event, self.facts, technical, structure),
                self.context,
                end,
                self.day,
                now,
            )
            yield {
                **proof,
                "originals": originals,
                "schedule": {key: self.context[key] for key in SCHEDULE_FIELDS},
                "sessions": self.context["sessions"],
            }
