"""Verify existing course archives offline. Never submit or regenerate a missing Run."""
from collections import defaultdict
from dataclasses import asdict
from datetime import date, datetime, timedelta
from hashlib import sha256
import json
from pathlib import Path
from types import SimpleNamespace

from app.backtest_center.codec import digest, encode
from scripts.research import subing_course_replay as replay
from scripts.research.subing_course_market import OUTPUT, check

AT = datetime.fromisoformat


def calendar(product, specs, segments, rank, labels):
    days = [r['trading_day'] for r in rank]
    check(days and days == sorted(set(days)) and (labels is None or list(labels) == days), 'CALENDAR')
    owners, opens, groups = {}, {}, defaultdict(list)
    for i, r in enumerate(rank):
        d, key = r['trading_day'], r['contract']
        at = AT(r['first_session_open'])
        check(at.utcoffset() is not None and (not i or opens[days[i-1]] < at), 'SESSION_ORDER')
        if labels is not None:
            label = labels[d]
            hits, stamp = label['hits'], label['known_at']
            check((hits is None if i < 5 else type(hits) is int and 0 <= hits <= 5)
                  and label['active'] is (None if hits is None else hits >= 2)
                  and (stamp is None if not i else stamp and AT(stamp) < at), 'ATTENTION_CLOCK')
        owners[date.fromisoformat(d)] = key
        opens[d] = at
        groups[key].append(r)
    check(len(groups) == len(specs) == len(segments), 'SEGMENTS')
    for i, ((key, rows), (cfg, _, _), seg) in enumerate(zip(groups.items(), specs, segments, strict=True)):
        start, end = rows[0]['trading_day'], rows[-1]['trading_day']
        stop = segments[i + 1]['start'] if i + 1 < len(segments) else days[-1]
        check((cfg.product, cfg.contract, str(cfg.start), str(cfg.end)) == (product, key, start, stop)
              and (seg['contract'], seg['start'], seg['end']) == (key, start, end)
              and (end < stop if i + 1 < len(segments) else end == stop), 'SEGMENT_ORDER')
    return owners, opens, groups


def minute_proof(product, specs, owners, opens, minutes):
    """Bind each physical day, including any archived outgoing leg, in original input order."""
    from app.market_data.research_inputs import payload_hash

    sessions, packets = defaultdict(list), {}
    for cfg, packet, _ in specs:
        packets[cfg.contract] = packet
        for s in packet.sessions:
            if cfg.start <= s.day <= cfg.end:
                sessions[cfg.contract, s.day].append(s)
    # JM's archived roll tapes can interleave the two contracts minute by minute.
    # Keep independent physical clocks and include the global ordinal in each hash.
    proofs, by_day, active = [], {}, 0
    for ordinal, ((key, at), minute) in enumerate(minutes.items()):
        bar, facts = minute.execution.bar, minute.execution.facts
        day = bar.trading_day
        pair = key, day
        owned = owners.get(day) == key
        native = packets[key].minutes[at]
        if pair not in by_day:
            check(pair in sessions and day in owners, 'MINUTE_DAY')
            windows = sessions[pair]
            start, stop = windows[0].start, windows[-1].end
            known = minute.facts_known_at
            check((not owned or opens[str(day)] == start) and start - timedelta(microseconds=1) <= known <= start
                  and (facts.physical_contract, facts.trading_day) == pair
                  and facts.source_id and facts.fees.source_id, 'DAILY_FACTS')
            terms = facts, known, minute.minimum_order, minute.maximum_order
            stream = sha256()
            by_day[pair] = start, stop, terms, stream
            proofs.append((key, str(day), owned, known.isoformat(), payload_hash(asdict(facts)),
                           minute.minimum_order, minute.maximum_order, stream))
        last, stop, terms, stream = by_day[pair]
        check((bar.product, bar.physical_contract, bar.frequency) == (product, key, '1m')
              and minute.active_rank1 is owned and bar.observation_eligible and native.session.day == day
              and bar.session_open_at == native.session.start and bar.session_close_at == stop
              and last < at == native.end == bar.bar_end == bar.confirmed_at == minute.received_at
              and minute.facts_known_at < at
              and terms == (facts, minute.facts_known_at, minute.minimum_order, minute.maximum_order)
              and (native.open, native.high, native.low, native.close) == (bar.open, bar.high, bar.low, bar.close)
              and bar.source_identity, 'RISK_MINUTE')
        stream.update(encode([ordinal, at.isoformat(), bar.source_identity, bar.session_open_at.isoformat(),
                              stop.isoformat(), *map(str, (bar.open, bar.high, bar.low, bar.close,
                                                          bar.volume, bar.open_interest))]).encode())
        by_day[pair] = at, stop, terms, stream
        active += int(owned)
    expected = sum(owners.get(m.session.day) == key for key, p in packets.items() for m in p.minutes.values())
    check(active == expected and all((key, d) in by_day for d, key in owners.items()), 'MINUTE_COVERAGE')
    return dict(count=len(minutes), active=active, physical_days=len(proofs),
                sha256=digest([[*parts, h.hexdigest()] for *parts, h in proofs]))


def prefix_proofs(groups, physical, labels, events):
    """Cut actual factor and crossing tapes before the following session, retaining warmup."""
    from scripts.research.subing_course_signals import observations

    result = []
    for key, rows in sorted(groups.items(), key=lambda item: -len(item[1])):
        if len(rows) < 2:
            continue
        n = len(rows) // 2
        day, cutoff = rows[n-1]['trading_day'], AT(rows[n]['first_session_open'])
        reference = [e for e in events if e['contract'] == key and e['trading_day'] <= day]
        if not reference:
            continue
        item = physical[key].item

        def clip(series):
            return [r for r in series if r['trading_day'] <= day and AT(r['bar_end']) < cutoff
                    and AT(r['confirmed_at']) < cutoff]

        partial = dict(product=item['product'], physical_contract=key,
                       frequencies={f: dict(bars=clip(v['bars'])) for f, v in item['frequencies'].items()},
                       crossings={f: clip(v) for f, v in item['crossings'].items()})
        before = None if labels is None else {r['trading_day']: labels[r['trading_day']] for r in rows[:n]}
        actual = observations({key: SimpleNamespace(contract=key, item=partial)}, rows[:n], before)
        check(actual == reference, 'PREFIX_DRIFT')
        result.append(dict(contract=key, through=day, before=cutoff.isoformat(), observations=len(actual),
                           observations_sha256=digest(actual)))
        if len(result) == 2:
            break
    check(result, 'NO_PREFIX')
    return result


def read_run(folder, frozen, events, selected, variant, ticks, specs, rank):
    from scripts.research.subing_course_audit import audit

    snap = replay.snapshot(frozen, variant, ticks, selected)
    uid = digest(snap)
    path, receipt = folder / (uid + '.json'), folder / (uid + '.audit')
    check(all(p.resolve() == p and p.is_file() for p in (path, receipt)), 'RUN_MISSING')
    record = json.loads(path.read_bytes())
    result = record['result']
    check(uid == record['run_id'] == digest(record['snapshot']) and snap == record['snapshot']
          and digest(result) == record['result_sha256'], 'RUN_IDENTITY')
    report, summary = result['report'], result['summary']
    applications = [{k: v for k, v in a.items() if k != 'status'} for a in report['applications']]
    check(all(report[k] == snap[k] for k in ('decision_policy', 'availability_policy', 'money_policy'))
          and summary['physical_contracts'] == frozen['physical_contracts']
          and summary['cost_basis'] == snap['money_policy'] and report['evaluation_initial_equity'] == '1000000'
          and report['evaluation_initial_position'] == 'FLAT'
          and AT(report['evaluation_start_at']) == AT(report['first_evaluation_session_open'])
          == AT(rank[0]['first_session_open']) and report['input_minute_count'] == sum(len(p.minutes) for _, p, _ in specs)
          and digest(report['dated_cost_profiles']) == digest({c.contract: t.snapshot() for c, _, t in specs})
          and report['filters'] == events and selected == applications, 'REPORT')
    stats = dict(run_id=uid, result_sha256=record['result_sha256'], **audit(result, specs, rank, ticks))
    check(receipt.read_bytes() == encode(stats).encode(), 'AUDIT_DRIFT')
    return dict(run_id=uid, result_sha256=record['result_sha256'], audit_sha256=digest(stats))


def current_proofs(folder, verifier_sha256, audit_code_sha256, input_sha256=None):
    """Allow distinct versions or inputs to coexist, never select a 'latest' result."""
    for path in folder.glob('verified-*.json'):
        check(path.resolve() == path and path.is_file(), 'VERIFICATION_PATH')
        item = json.loads(path.read_bytes())
        check(path.stem == 'verified-' + digest(item), 'VERIFICATION_DRIFT')
        if ((item['verifier_sha256'], item['audit_code_sha256']) == (verifier_sha256, audit_code_sha256)
                and (input_sha256 is None or item['input_sha256'] == input_sha256)):
            yield path


def verify(window, product, inputs, labels, loader):
    from scripts.research import subing_course_audit
    from scripts.research.subing_course_signals import observations, schedule

    folder = OUTPUT / window / product
    check(folder.resolve() == folder and folder.is_dir(), 'ARCHIVE_PATH')
    specs, segments, rank, minutes, physical = inputs
    owners, opens, groups = calendar(product, specs, segments, rank, labels)
    proof = minute_proof(product, specs, owners, opens, minutes)
    events = observations(physical, rank, labels)
    prefixes = prefix_proofs(groups, physical, labels, events)
    frozen = replay.fingerprint(window, product, inputs, events, labels, loader, proof=proof)
    runs = []
    check(frozen['risk_minutes'] == proof and frozen['segments'] == digest(segments), 'RISK_PROOF')
    for variant in replay.variants(labels):
        selected = list(schedule(events, variant).values())
        for ticks in (1, 2):
            runs.append(read_run(folder, frozen, events, selected, variant, ticks, specs, rank))
    data = dict(window=window, product=product, input_sha256=frozen['input_sha256'], runs=runs,
                risk_minutes=proof, segments_sha256=digest(segments), prefixes=prefixes,
                audit_code_sha256=sha256(Path(subing_course_audit.__file__).read_bytes()).hexdigest(),
                verifier_sha256=sha256(Path(__file__).read_bytes()).hexdigest())
    pin = digest(data)
    path = folder / ('verified-' + pin + '.json')
    existing = current_proofs(folder, data['verifier_sha256'], data['audit_code_sha256'], data['input_sha256'])
    check(path.resolve() == path and all(p == path for p in existing), 'VERIFICATION_DRIFT')
    replay.seal(path, data)
    print('VERIFIED', window, product, pin, len(runs), flush=True)


if __name__ == '__main__':
    replay.main(verify, __file__)
