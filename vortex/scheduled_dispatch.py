"""Process the due Telegram queue in trigger order on each existing heartbeat."""
from __future__ import annotations

import json
from collections import Counter
from datetime import datetime, timedelta, timezone

from .autonomous_content import Evidence
from .autonomous_runner import run as run_editions, STATE_FILE
from .autonomous_schedule import (
    ET, SLOTS, catchup_slots, eligible_on, publication_key, retryable, season_id, slot_start,
    special_triggers, SERIES, EVENING_WATCH_SLOTS, weekly_analysis_slot, schedule_catalogue,
)
from .bot import STATE, read_state, write_state, run as run_legacy
from .fpl import collect_snapshot
from .outbox import RECEIPTS, STATUS as OUTBOX_STATUS, queued_files, run as run_outbox
from .publishing_window import OPEN_MINUTE, WINDOW_LABEL, allowed, publishing_date
from .queue_retry import ATTEMPTS, failure_reason, retry_source
from .daily_price_schedule import enabled as new_daily_prices
from .schedule import NOTEBOOK_SLOTS, SLOT_CRONS, WEEKLY_DUAL_BOARDS, legacy_slots
from .telegram_spacing import DeliveryDeferred, blocked_until, enabled as spacing_enabled
from .unified_runner import PENDING as NEWS_PENDING, RECEIPTS as NEWS_RECEIPTS, run as run_news

REPORT = STATE / 'scheduled_dispatch_status.json'
AUDIT = STATE / 'publishing_audit.json'
LEGACY = STATE / 'scheduled_legacy_attempts.json'
FIRST_RUN_NEWS_MINUTE = 43
LEGACY_RECEIPTS = STATE / 'deliveries.json'


def legacy_jobs(now, ledger, checks):
    local = now.astimezone(ET)
    for name, (hour, minute) in legacy_slots(local).items():
        trigger = local.replace(hour=hour, minute=minute, second=0, microsecond=0)
        key = f'{local.date()}:{name}'
        check = checks.get(key, {})
        if trigger > now or not retryable(check):
            continue
        related = [v for k, v in ledger.items() if k == key or k.startswith(key + ':GW')]
        if any(v.get('delivered') for v in related):
            original = ledger.get(key, {})
            # Only a *known* partial Sunday board attempt can finish Discord. Pending
            # acceptance still requires reconciliation; never resend Telegram.
            if not (name in WEEKLY_DUAL_BOARDS and check.get('status') == 'held'
                    and original.get('delivered') and not original.get('discord_delivered')
                    and not original.get('discord_send_pending')):
                continue
        cron = next((cron for cron, slot in SLOT_CRONS.items() if slot == name), None)
        if cron:
            yield trigger, key, name, cron


def due_legacy(now, ledger, checks):
    """Return the earliest original slot for callers that only inspect one."""
    job = min(legacy_jobs(now, ledger, checks), default=None)
    return job[1:] if job else None


def legacy_delivery(now, snapshot, key, cron, checks):
    audit = {}
    result = run_legacy('auto', cron, snapshot=snapshot, now=now, audit=audit)
    checks[key] = {
        'status': 'held' if result else 'checked',
        'attempts': checks.get(key, {}).get('attempts', 0) + 1,
        'at': now.isoformat(),
        **audit,
    }
    write_state(LEGACY, checks)
    return audit.get('generated', False), audit.get('error') or (
        'Legacy publisher returned exit code ' + str(result) if result else None
    )


def telegram_ids(path):
    return {row['telegram_message_id'] for row in read_state(path).values()
            if row.get('delivered') and row.get('telegram_message_id') is not None}



def upcoming_editorial(slot, trigger):
    result = {'post': slot.edition, 'trigger': trigger.isoformat()}
    if slot.display_name:
        result['display_name'] = slot.display_name
    return result


def record_price_ownership(snapshot, editorial):
    """Keep spaced observations and return a baseline old enough for comparison."""
    from .price_prediction_board import ownership_snapshot, observe_settlement

    if observe_settlement(snapshot, editorial):
        write_state(STATE_FILE, editorial)
    latest = editorial.get('_price_ownership') or {}
    try:
        elapsed = snapshot.fetched_at - datetime.fromisoformat(latest['at'])
    except (KeyError, TypeError, ValueError):
        elapsed = None
    if elapsed is not None and elapsed < timedelta(minutes=5):
        return editorial.get('_price_ownership_previous', {})

    observation = ownership_snapshot(snapshot)
    if not any(value is not None for value in observation['players'].values()):
        return latest
    editorial['_price_ownership_previous'] = latest
    editorial['_price_ownership'] = observation
    write_state(STATE_FILE, editorial)
    return latest


def observe_during_deferral(snapshot):
    if getattr(snapshot, 'game_config', None) is not None:
        record_price_ownership(snapshot, read_state(STATE_FILE))


def expiring_job(job, now):
    """Finite non-press windows outrank flexible overdue content."""
    from .unified_runner import rotation_due
    return ((job[1] == 'editorial' and job[3].edition in {
        'price-prediction', 'saturday-fdr-grid',
        'most-transferred-in', 'team-decision-desk'})
        or (job[1] == 'news' and rotation_due(now)))


def exclusive_cutover_jobs(jobs, now, research_due=False):
    """Retain every real due job. Idle news scans are not publications."""
    from .unified_runner import rotation_due
    if research_due or any(expiring_job(job, now) for job in jobs):
        return [job for job in jobs if job[1] != 'news' or rotation_due(now)]
    return jobs


def dispatch_priority(job, now):
    from .price_prediction_board import PRICE_GRACE
    from .unified_runner import rotation_due
    trigger, lane, key, payload = job
    if expiring_job(job, now):
        if lane == 'news' and rotation_due(now):
            target = now.astimezone(ET).replace(hour=20, minute=0, second=0, microsecond=0)
            expiry = target + timedelta(minutes=30)
        else:
            expiry = trigger + (PRICE_GRACE if payload.edition == 'price-prediction' else timedelta(minutes=30))
        return (0, expiry, trigger, lane, key)
    # Give the requested clock a chance before ordinary catch-up, without
    # bypassing press, hard expiry, or the shared 45-minute send fence.
    if lane == 'legacy' and payload[0] in WEEKLY_DUAL_BOARDS:
        return (0.5, trigger, trigger, lane, key)
    return (1 if payload in EVENING_WATCH_SLOTS else 2, trigger, trigger, lane, key)


def run(now=None, cron=None, snapshot=None):
    injected_time = now is not None
    now = now or datetime.now(timezone.utc)
    schedule_catalogue()
    from .daily_cutover import slots as daily_slots, research_window, prepare as prepare_daily
    research_slots = [slot for slot in daily_slots(now) if research_window(slot, now)]
    if research_slots:
        from .outbox import QUEUE
        try:
            snapshot = snapshot or retry_source(collect_snapshot)
            state = read_state(STATE_FILE)
            if getattr(snapshot, 'game_config', None) is not None:
                record_price_ownership(snapshot, state)
            if len(research_slots) == 1 and prepare_daily(research_slots[0], snapshot, now, state, QUEUE,
                    read_state(STATE / 'cutover_featured_players.json'),
                    (lambda: now) if injected_time else (lambda: datetime.now(timezone.utc))):
                write_state(STATE_FILE, state)
                return {'status': 'research-verified', 'new_posts': 0, 'edition': research_slots[0].edition}
        except (RuntimeError, ValueError, KeyError, TypeError, OSError):
            pass
        # A completed or unavailable research lane must not consume an
        # otherwise usable overnight send opportunity.
    if not allowed(now):
        # Advance research is read-only; run the overnight weekly matrix
        # lanes even while regular publishing is closed. A later heartbeat can
        # recover missing evidence without interfering with press priority.
        if snapshot is not None:
            from .autonomous_schedule import (fdr_phase, fdr_research_valid, SATURDAY_FDR_GRID, FDR_RESEARCH_STATE)
            from .unified_runner import prepare_rotation_research, rotation_research_due
            from .research_gap import verified_gap
            clock = (lambda: now) if injected_time else (lambda: datetime.now(timezone.utc))
            try:
                state = read_state(STATE_FILE)
                if rotation_research_due(now) and prepare_rotation_research(snapshot, now, clock=clock):
                    return {'status': 'research-verified', 'new_posts': 0, 'edition': 'rotation-planner'}
                if fdr_phase(now) == 'research':
                    target = slot_start(SATURDAY_FDR_GRID, now)
                    if not fdr_research_valid(state, snapshot, target):
                        from .evening_intelligence import build_evening
                        build_evening(SATURDAY_FDR_GRID, snapshot, now, Evidence(snapshot, now))
                        checked = clock()
                        if verified_gap(checked.isoformat(), target):
                            state[FDR_RESEARCH_STATE] = {'date': now.astimezone(ET).date().isoformat(),
                                'gw': snapshot.gameweek(), 'season': season_id(snapshot, now),
                                'verified': True, 'fetched_at': snapshot.fetched_at.isoformat(),
                                'checked_at': checked.isoformat()}
                            write_state(STATE_FILE, state)
                            return {'status': 'research-verified', 'new_posts': 0, 'edition': 'saturday-fdr-grid'}
            except (RuntimeError, ValueError, KeyError, TypeError, OSError, AttributeError) as error:
                print('Overnight advance research: ' + failure_reason(error))
        # Earlier price check is a read-only branch on the existing heartbeat.
        # Never publish outside the approved window.
        if (snapshot is not None and getattr(snapshot, 'game_config', None) is not None
                and not new_daily_prices()):
            from .price_prediction_board import opportunity, RESEARCH_KEY
            from .editorial_inputs import RequiredInput
            state = read_state(STATE_FILE)
            record_price_ownership(snapshot, state)
            try:
                _, info = opportunity(snapshot, now, state)
                if info.get('status') == 'research-verified':
                    write_state(STATE_FILE, state)
                    return {'status': 'research-verified', 'new_posts': 0, 'edition': 'price-prediction'}
            except RequiredInput:
                pass
        result = {'status': 'deferred-outside-window', 'at': now.isoformat(),
                  'new_posts': 0, 'window': WINDOW_LABEL, 'queue_enumerated': False}
        print(json.dumps(result, sort_keys=True))
        return result

    previous_report = read_state(REPORT) if spacing_enabled() else {}
    from .autonomous_schedule import fdr_phase
    from .unified_runner import rotation_research_due
    dedicated_research = rotation_research_due(now) or fdr_phase(now) == 'research'
    if (until := blocked_until(now)) and not dedicated_research:
        observe_during_deferral(snapshot)
        result = {**previous_report, 'status': 'deferred-telegram-spacing',
                  'at': now.isoformat(), 'eastern_at': now.astimezone(ET).isoformat(),
                  'scheduled_cron': cron, 'next_telegram_at': until.isoformat(),
                  'new_posts': 0, 'telegram_messages_sent': 0}
        for field in ('posts_generated', 'posts_retried', 'posts_failed', 'posts_retry_pending'):
            result[field] = 0
        # Report the specific weekly board if one is waiting on the spacing
        # fence. This reads receipts only; no sources or publishers are called.
        waiting = 'due-queue'
        try:
            due = (job for job in legacy_jobs(now, read_state(LEGACY_RECEIPTS), read_state(LEGACY))
                   if job[2] in WEEKLY_DUAL_BOARDS)
            first = min(due, default=None)
            if first:
                waiting = first[2]
        except (OSError, ValueError, TypeError, KeyError):
            pass  # A receipt read failure must never weaken the cooldown fence.
        result.update(queue_enumerated=False, posts_due=None, posts_processed=0,
                      queue_items_unprocessed=None,
                      next_due={'post': waiting, 'trigger': until.isoformat()})
        result['source_error'] = None
        write_state(REPORT, result)
        print('SCHEDULED PUBLISH REPORT ' + json.dumps(result, ensure_ascii=False))
        return result

    editorial = read_state(STATE_FILE)
    checks = read_state(LEGACY)
    legacy = read_state(LEGACY_RECEIPTS)
    outbox_state = read_state(OUTBOX_STATUS)
    news_pending = read_state(NEWS_PENDING)
    cutoff = (now - timedelta(days=14)).isoformat()
    audit = {key: row for key, row in read_state(AUDIT).items()
             if row.get('timestamp', '') >= cutoff}
    ledger_paths = (LEGACY_RECEIPTS, RECEIPTS, NEWS_RECEIPTS)
    known_ids = set().union(*(telegram_ids(path) for path in ledger_paths))
    run_key = now.isoformat()
    local = now.astimezone(ET)
    jobs = [(trigger, 'legacy', key, (name, scheduled))
            for trigger, key, name, scheduled in legacy_jobs(now, legacy, checks)]
    pending = []
    last_news_scan = previous_report.get("last_news_scan")
    source_error = None
    price_status = {'status': 'unavailable'}
    candidate_price_research = None
    try:
        snapshot = snapshot or retry_source(collect_snapshot)
    except (RuntimeError, ValueError, OSError) as exc:
        snapshot = None
        source_error = failure_reason(exc)
    if snapshot is None:
        for slot in SLOTS:
            if slot == SERIES or not eligible_on(slot, now):
                continue
            trigger = slot_start(slot, now)
            if trigger <= now:
                jobs.append((trigger, 'editorial', f'{local.date()}:{slot.edition}:snapshot', slot))
    else:
        gw, season = snapshot.gameweek(), season_id(snapshot, now)
        evidence = Evidence(snapshot, now)
        if getattr(snapshot, 'game_config', None) is not None and not new_daily_prices():
            from .price_prediction_board import opportunity
            from .editorial_inputs import RequiredInput
            evidence.price_previous = record_price_ownership(snapshot, editorial)
            try:
                from .price_prediction_board import RESEARCH_KEY
                candidate_state = dict(editorial)
                price_slot, price_status = opportunity(snapshot, now, candidate_state)
                if price_status.get('status') == 'research-verified':
                    candidate_price_research = candidate_state.get(RESEARCH_KEY)
                if price_slot is not None:
                    evidence.price_research = price_status['research']
                if price_slot is not None:
                    trigger = datetime.fromisoformat(price_status['trigger'])
                    if trigger > now:
                        pending.append(upcoming_editorial(price_slot, trigger))
                    else:
                        jobs.append((trigger, 'editorial', publication_key(price_slot, now, gw, season), price_slot))
            except RequiredInput as exc:
                price_status = {'status': 'unavailable', 'reason': str(exc)}
        for slot in catchup_slots(now, editorial, gw, season, limit=None):
            jobs.append((slot_start(slot, now), 'editorial',
                         publication_key(slot, now, gw, season), slot))
        from .daily_cutover import eligible as daily_eligible, day_key, RESEARCH_STATE, claimed_ids
        from .outbox import QUEUE
        for daily in daily_slots(now):
            if daily_eligible(daily, snapshot, now, editorial):
                evidence.daily_research = editorial[RESEARCH_STATE][daily.edition]
                try:
                    evidence.daily_excluded = claimed_ids(snapshot, now, QUEUE, read_state(STATE / 'cutover_featured_players.json'))
                except (RuntimeError, ValueError, KeyError, TypeError, OSError):
                    continue  # Unsafe historical state must not block unrelated slots.
                jobs.append((slot_start(daily, now), 'editorial', day_key(daily, now), daily))
        series = weekly_analysis_slot(snapshot, now, editorial)
        if series is not None:
            key = publication_key(series, now, gw, season)
            if retryable(editorial.get(key, {})):
                jobs.append((slot_start(series, now), 'editorial', key, series))
        for slot, trigger in special_triggers(snapshot, now):
            key = publication_key(slot, now, gw, season)
            if retryable(editorial.get(key, {})):
                if trigger is None or trigger > now:
                    pending.append({'post': slot.edition, 'trigger': trigger.isoformat() if trigger else None})
                else:
                    jobs.append((trigger, 'editorial', key, slot))
        check_news = cron is None or cron.startswith(f'{FIRST_RUN_NEWS_MINUTE} ')
        if spacing_enabled():
            check_news = not last_news_scan or now - datetime.fromisoformat(last_news_scan) >= timedelta(hours=1)
        from .unified_runner import rotation_due
        if check_news or news_pending or rotation_due(now):
            check_news = check_news or rotation_due(now)
            retry_times = [datetime.fromisoformat(item['queued_at']) for item in news_pending.values()
                           if item.get('queued_at') and item.get('attempts', 0) < ATTEMPTS]
            jobs.append((min(retry_times, default=now), 'news', f'{run_key}:news', check_news))

    owned_files = {row.get('file') for row in editorial.values()}
    for trigger, file in queued_files(now):
        prior = outbox_state.get(file.name, {})
        if prior.get('status') == 'delivered' or prior.get('attempts', 0) >= ATTEMPTS:
            continue
        if f'outbox/{file.name}' not in owned_files:
            jobs.append((trigger, 'outbox', file.name, file))
    # Research occupies its own heartbeat, never a competing publication run.
    from .unified_runner import rotation_research_due
    research_window = (candidate_price_research is not None
                       or rotation_research_due(now) or fdr_phase(now) == 'research')
    original_jobs = jobs
    jobs = exclusive_cutover_jobs(jobs, now, research_window)
    if price_status.get('status') == 'due' and not any(
            lane == 'editorial' and payload.edition == 'price-prediction' for _, lane, _, payload in jobs):
        price_status['status'] = 'skipped-schedule-conflict'
    # Do not begin research on a run that had another real publication queued,
    # even when the exclusivity guard removed it.
    from .unified_runner import rotation_due
    real_jobs = [job for job in original_jobs if job[1] != 'news' or rotation_due(now)]
    cooldown = blocked_until(now)
    # A reserved cooldown is time to do read-only research, not a reason to
    # discard it. Require a buffer before the next possible send.
    safe_read_only = (dedicated_research and cooldown is not None
                      and cooldown - now >= timedelta(minutes=25))
    research_allowed = snapshot is not None and (not real_jobs or safe_read_only)
    # The cooldown prevents a second send, not an isolated read-only check.
    if dedicated_research and blocked_until(now):
        # Keep due weekly boards visible to the common cooldown barrier. Otherwise
        # the concurrent research window drops it from the report and
        # the workflow can't wake for the first safe send.
        jobs = [job for job in jobs if job[1] == 'legacy' and job[3][0] in WEEKLY_DUAL_BOARDS]
    if candidate_price_research is not None:
        if research_allowed:
            from .price_prediction_board import RESEARCH_KEY
            editorial[RESEARCH_KEY] = candidate_price_research
            write_state(STATE_FILE, editorial)
        else:
            price_status['status'] = 'skipped-schedule-conflict'
    if research_allowed and candidate_price_research is None:
        from .unified_runner import prepare_rotation_research
        clock = (lambda: now) if injected_time else (lambda: datetime.now(timezone.utc))
        try:
            prepare_rotation_research(snapshot, now, clock=clock)
        except (RuntimeError, ValueError, KeyError, TypeError, OSError):
            pass
    # FDR is a strict weekly phase, not a generic late catch-up.
    from .autonomous_schedule import SATURDAY_FDR_GRID, FDR_RESEARCH_STATE, fdr_phase, fdr_research_valid
    phase = fdr_phase(now)
    if research_allowed and candidate_price_research is None and phase == 'research':
        from .evening_intelligence import build_evening
        try:
            from .research_gap import verified_gap
            target = slot_start(SATURDAY_FDR_GRID, now)
            if fdr_research_valid(editorial, snapshot, target):
                raise ValueError('FDR research already verified for this edition')
            build_evening(SATURDAY_FDR_GRID, snapshot, now, evidence)
            checked = now if injected_time else datetime.now(timezone.utc)
            if not verified_gap(checked.isoformat(), target):
                raise ValueError('FDR research completed after cutoff')
            editorial[FDR_RESEARCH_STATE] = {
                'date': local.date().isoformat(), 'gw': snapshot.gameweek(),
                'season': season_id(snapshot, now), 'verified': True,
                'fetched_at': snapshot.fetched_at.isoformat(),
                'checked_at': checked.isoformat(),
            }
            write_state(STATE_FILE, editorial)
        except (RuntimeError, ValueError, KeyError, TypeError, OSError):
            pass  # No verified research means no post.
    if phase == 'post':
        if snapshot is None or not fdr_research_valid(editorial, snapshot, now):
            jobs = [job for job in jobs if job[1] != 'editorial' or job[3] != SATURDAY_FDR_GRID]
    rows = []
    processed_jobs = 0
    deferred = None
    # The 8 PM edition gets the next open send window once it is due.
    for trigger, lane, key, payload in sorted(jobs, key=lambda item: dispatch_priority(item, now)):
        if until := blocked_until(now if injected_time else datetime.now(timezone.utc)):
            deferred = (upcoming_editorial(payload, until) if lane == 'editorial' else
                        {'post': payload[0] if lane == 'legacy' else lane, 'trigger': until.isoformat()})
            break
        live_now = now if injected_time else datetime.now(timezone.utc)
        if lane == 'editorial' and payload.edition in ('most-transferred-in', 'team-decision-desk'):
            from .daily_cutover import eligible as daily_eligible
            if not daily_eligible(payload, snapshot, live_now, read_state(STATE_FILE)):
                continue
        if lane == 'editorial' and payload.edition == 'saturday-fdr-grid' and fdr_phase(live_now) != 'post':
            continue
        if lane == 'news' and rotation_due(now) and not rotation_due(live_now):
            continue
        if lane == 'editorial' and payload.edition == 'price-prediction':
            from .price_prediction_board import PRICE_GRACE
            live_now = now if injected_time else datetime.now(timezone.utc)
            if live_now >= trigger + PRICE_GRACE:
                price_status['status'] = 'missed-window'
                continue
        processed_jobs += 1
        post = payload.edition if lane == 'editorial' else payload[0] if lane == 'legacy' else key
        row = {'post_id': key, 'type': post, 'trigger': trigger.isoformat(),
               'timestamp': run_key, 'status': 'PENDING', 'attempts': 0}
        if lane == 'editorial' and payload.display_name:
            row['display_name'] = payload.display_name
        audit[key] = row
        write_state(AUDIT, audit)
        error, generated, attempts = None, False, 0
        news_rows = []
        try:
            if lane == 'legacy':
                if snapshot is None and payload[0] not in NOTEBOOK_SLOTS:
                    raise RuntimeError(source_error)
                generated, error = legacy_delivery(now, snapshot, key, payload[1], checks)
                attempts = checks[key]['attempts']
            elif lane == 'editorial':
                if snapshot is None:
                    raise RuntimeError(source_error)
                edition = run_editions(now=now, snapshot=snapshot, selected_slots=[payload],
                                       evidence=evidence).get('editions', [{}])[0]
                generated, attempts = edition.get('generated', False), edition.get('attempts', 0)
                if edition.get('status') in ('held', 'queued-or-partial'):
                    error = edition.get('reason') or 'Telegram delivery incomplete; see outbox receipt'
            elif lane == 'news':
                run_news(now=now, snapshot=snapshot, drain=True, pending_only=not payload,
                         audit_rows=news_rows, live_clock=(lambda: now) if injected_time else (lambda: datetime.now(timezone.utc)))
                if payload:
                    last_news_scan = run_key
            else:
                if run_outbox(now if injected_time else datetime.now(timezone.utc),
                              target_file=payload, telegram_primary=True):
                    entry = read_state(OUTBOX_STATUS).get(payload.name, {})
                    error = entry.get('reason') or 'Outbox delivery incomplete'
                    attempts = entry.get('attempts', 0)
        except DeliveryDeferred as exc:
            processed_jobs -= 1
            deferred = {'post': post, 'trigger': exc.until.isoformat()}
            row['status'] = 'DEFERRED'
            audit[key] = row
            for item in news_rows:
                audit[item['post_id']] = item
            write_state(AUDIT, audit)
            rows.extend(news_rows)
            break
        except (RuntimeError, ValueError, OSError, KeyError, TypeError) as exc:
            error = failure_reason(exc)
            if lane == 'legacy' and (snapshot is not None or payload[0] in NOTEBOOK_SLOTS):
                attempts = checks.get(key, {}).get('attempts', 0) + 1
                checks[key] = {'status': 'held', 'reason': error, 'attempts': attempts, 'at': run_key}
                write_state(LEGACY, checks)
            if lane == 'editorial' and snapshot is not None:
                current = read_state(STATE_FILE)
                prior = current.get(key, {})
                attempts = prior.get('attempts', 0) + 1
                current[key] = {**prior, 'status': 'held', 'reason': error, 'attempts': attempts}
                write_state(STATE_FILE, current)
        current_ids = set().union(*(telegram_ids(path) for path in ledger_paths))
        new_ids = sorted(current_ids - known_ids)
        known_ids.update(current_ids)
        receipt_rows = read_state(LEGACY_RECEIPTS) if lane == 'legacy' else {}
        receipt_ids = [item.get('telegram_message_id') for identity, item in receipt_rows.items()
                       if (identity == key or identity.startswith(key + ':GW')) and item.get('delivered')]
        row.update(confirmed_telegram_message_ids=receipt_ids or new_ids, status='FAILED' if error and attempts >= ATTEMPTS else 'RETRY' if error
                   else 'POSTED' if new_ids else 'CHECKED',
                   generated=generated, telegram_message_ids=new_ids, error=error, attempts=attempts,
                   completed_at=datetime.now(timezone.utc).isoformat())
        for item in news_rows:
            item['telegram_message_ids'] = ([item['telegram_message_id']]
                                            if item.get('telegram_message_id') in new_ids else [])
            if item['status'] == 'POSTED' and not item['telegram_message_ids']:
                item['status'] = 'CHECKED'
            audit[item['post_id']] = item
        write_state(AUDIT, audit)
        rows.extend(news_rows or [row])
        print(json.dumps(row, ensure_ascii=False))

    upcoming = [upcoming_editorial(slot, slot_start(slot, now))
                for slot in (*SLOTS, *daily_slots(now)) if slot_start(slot, now) > now
                and eligible_on(slot, now)]
    for name, (hour, minute) in legacy_slots(local).items():
        trigger = local.replace(hour=hour, minute=minute, second=0, microsecond=0)
        if trigger > now:
            upcoming.append({'post': name, 'trigger': trigger.isoformat()})
    retry_at = now + timedelta(minutes=15)
    if allowed(retry_at):
        retry_editions = {row['type'] for row in rows if row['status'] == 'RETRY'}
        upcoming.extend(upcoming_editorial(slot, retry_at) for slot in EVENING_WATCH_SLOTS
                        if slot.edition in retry_editions)
    upcoming.extend(item for item in pending if item['trigger'])
    if price_status.get('status') in ('waiting', 'research-verified') and price_status.get('trigger'):
        if datetime.fromisoformat(price_status['trigger']) > now:
            upcoming.append({'post':'price-prediction','trigger':price_status['trigger']})
    if local.weekday() == 4:
        rotation_at = local.replace(hour=20, minute=0, second=0, microsecond=0)
        if rotation_at > now:
            upcoming.append({'post':'rotation-planner','trigger':rotation_at.isoformat()})
    if not upcoming:
        tomorrow = local + timedelta(days=1)
        upcoming = [upcoming_editorial(slot, slot_start(slot, tomorrow))
                    for slot in SLOTS if slot_start(slot, tomorrow) > now
                    and eligible_on(slot, tomorrow)]
        upcoming.extend({'post': name, 'trigger': tomorrow.replace(
            hour=hour, minute=minute, second=0, microsecond=0).isoformat()}
            for name, (hour, minute) in legacy_slots(tomorrow).items())
    audit[run_key] = {'status': 'RUN', 'timestamp': run_key, 'posts': rows}
    write_state(AUDIT, audit)
    counts = Counter(row['status'] for row in rows)
    posted = sum(bool(row['telegram_message_ids']) for row in rows)
    messages = sum(len(row['telegram_message_ids']) for row in rows)
    result = {
        'status': 'published' if posted else 'held' if counts['RETRY'] or counts['FAILED'] or source_error
                  else 'no-new-verified-content',
        'at': run_key, 'eastern_at': local.isoformat(), 'scheduled_cron': cron,
        'queue_enumerated': True, 'posts_due': len(jobs), 'posts_processed': len(rows),
        'queue_items_unprocessed': len(jobs) - processed_jobs,
        'posts_generated': sum(row['generated'] for row in rows),
        'new_posts': posted, 'telegram_messages_sent': messages, 'posts_retried': sum(row['attempts'] > 1 for row in rows),
        'posts_failed': counts['FAILED'], 'posts_retry_pending': counts['RETRY'],
        'posts_pending_trigger': len(pending), 'pending_triggers': pending, 'next_due': deferred or min(upcoming, key=lambda item: datetime.fromisoformat(item['trigger']), default=None),
        'source_error': source_error,
        'price_prediction': price_status,
        'last_news_scan': last_news_scan,
        'next_telegram_at': deferred['trigger'] if deferred else None,
    }
    write_state(REPORT, result)
    print('SCHEDULED PUBLISH REPORT ' + json.dumps(result, ensure_ascii=False))
    return result


def followup_wait(report, now, started_at, cooldown=None):
    """Return seconds until another useful dispatch within this publishing day."""
    local = now.astimezone(ET)
    if not allowed(now):
        hour, minute = divmod(OPEN_MINUTE, 60)
        target = local.replace(hour=hour, minute=minute, second=0, microsecond=0)
    else:
        timestamp = report.get('at')
        next_due = (report.get('next_due') or {}).get('trigger')
        if not timestamp or not next_due or datetime.fromisoformat(timestamp) < started_at:
            return 0
        target = max(datetime.fromisoformat(next_due), cooldown or now)
    delay = (target.astimezone(timezone.utc) - now.astimezone(timezone.utc)).total_seconds()
    same_day = not allowed(now) or publishing_date(target) == publishing_date(now)
    wake = target.astimezone(timezone.utc) + timedelta(seconds=1)
    if 0 < delay <= 65 * 60 and same_day and allowed(wake):
        return int(delay) + 1
    return 0


def prepare_weekly_research(snapshot, now, *, clock=None):
    """Read-only catch-up; isolate failures and never displace a due post."""
    from . import monday_intelligence
    clock = clock or (lambda: datetime.now(timezone.utc))
    failed = False
    for module in (monday_intelligence,):
        if not module.research_due(now):
            continue
        try:
            if module.prepare_research(snapshot, now, clock=clock):
                return True, failed
        except (RuntimeError, ValueError, OSError, KeyError, TypeError) as error:
            print('Weekly advance research: ' + module.__name__ + ': ' + failure_reason(error))
            failed = True
    return False, failed


def protected_research_due(now):
    from .daily_cutover import slots as daily_slots, research_window
    from .autonomous_schedule import fdr_phase
    from .unified_runner import rotation_research_due
    return (any(research_window(slot, now) for slot in daily_slots(now))
            or rotation_research_due(now)
            or fdr_phase(now) == 'research')


def weekly_catchup_safe(report, now):
    if protected_research_due(now):
        return False
    # During an active publishing day, only use an idle pass or an established
    # cooldown. Never preempt an existing edition or a dedicated research pass.
    if report.get('status') == 'deferred-telegram-spacing':
        until = report.get('next_telegram_at')
        return bool(until and datetime.fromisoformat(until) - now >= timedelta(minutes=30))
    if report.get('status') not in ('no-new-verified-content', 'published'):
        return False
    if not report.get('queue_enumerated') or report.get('source_error'):
        return False
    due = report.get('next_due') or {}
    trigger = due.get('trigger')
    return bool(trigger and datetime.fromisoformat(trigger) - now >= timedelta(minutes=30)
                and not report.get('posts_failed') and not report.get('posts_retry_pending'))


def process_gameweek_priority(snapshot, now, *, clock, run_press):
    """Process protected news or reserve its next send without dropping regular jobs."""
    from . import deadline_priority as priority
    from .publishing_window import before_cutoff
    from .telegram_spacing import DeliveryDeferred
    press_rows = read_state(priority.PRESS_STATE)
    editorial = read_state(STATE_FILE)
    plan = priority.focus(snapshot, now, press_rows, editorial)
    # Once both press receipts exist, Value goes before optional press edits.
    if plan and plan[0] == priority.VALUE_BOARD.edition:
        cutoff = plan[2]
        if not allowed(now):
            return priority.report(now, plan, reason="outside publishing window")
        if until := blocked_until(now):
            return priority.report(now, (plan[0], min(until, cutoff), cutoff), reason="shared send cooldown")
        with before_cutoff(cutoff):
            if clock() >= cutoff:
                return priority.report(now, plan, reason="Value Board deadline cutoff passed")
            try:
                outcome = run_editions(now=now, snapshot=snapshot, selected_slots=[priority.VALUE_BOARD])
            except DeliveryDeferred as error:
                return priority.report(now, (plan[0], min(error.until, cutoff), cutoff), reason="shared send cooldown")
        row = (outcome.get("editions") or [{}])[0]
        completed = row.get("status") in ("delivered", "already-delivered")
        live = clock()
        if completed:
            # Resume the unchanged regular queue at the first actual safe slot.
            resume = blocked_until(live) or live + timedelta(seconds=5)
            following = ("due-queue", resume, cutoff)
        else:
            following = (plan[0], min(live + priority.HEARTBEAT, cutoff), cutoff)
        return priority.report(live, following, status="deadline-value-checked",
                               delivered=row.get("status") == "delivered",
                               reason=row.get("reason") or row.get("status"))

    from .matchday_press import matchdays
    day = next((d for d in matchdays(snapshot, now) if d["gw"] == snapshot.gameweek()), None)
    if not day:
        return None
    cutoff = priority.press_cutoff(day)
    if now >= cutoff:
        return None
    # Source collection can run before the reserved window. The transport also
    # enforces the cutoff during upload retries, not just at dispatch time.
    with before_cutoff(cutoff):
        sent = run_press()
    live = clock()
    refreshed = priority.focus(snapshot, live, read_state(priority.PRESS_STATE), editorial)
    if sent:
        if not refreshed:
            refreshed = ("press-roundup", min(live + priority.HEARTBEAT, cutoff), cutoff)
        elif (until := blocked_until(live)) and refreshed[0] == priority.VALUE_BOARD.edition:
            refreshed = (refreshed[0], min(until, cutoff), cutoff)
        return priority.report(live, refreshed, status="deadline-press-checked")
    return priority.report(live, refreshed) if refreshed else None


def main():
    import os
    import sys
    if len(sys.argv) == 3 and sys.argv[1] == '--followup-wait':
        now = datetime.now(timezone.utc)
        started = datetime.fromtimestamp(int(sys.argv[2]), timezone.utc)
        print(followup_wait(read_state(REPORT), now, started, blocked_until(now)))
        return 0
    snapshot = None
    press_error = False
    if os.getenv('GITHUB_EVENT_NAME') in ('schedule', 'push', 'workflow_dispatch'):
        from .matchday_press import run as press_run
        from .telegram import TelegramClient
        from .syndication import DiscordWebhookClient
        try:
            snapshot = retry_source(collect_snapshot)
            now = datetime.now(timezone.utc)
            # Read-only price baseline collection pending the two approved
            # graphics. No queue entry or transport is created here.
            from .daily_price_observer import observe as observe_daily_prices
            try:
                observe_daily_prices(snapshot, now, STATE / "daily_price_evidence.json")
            except (OSError, ValueError, TypeError, KeyError) as error:
                print("Daily price evidence: " + failure_reason(error))
            from . import deadline_priority as priority
            live_clock = lambda: datetime.now(timezone.utc)
            def run_press():
                return press_run(snapshot, now, read_state, write_state, TelegramClient,
                                 live_clock=live_clock,
                                 discord_factory=DiscordWebhookClient if os.getenv('DISCORD_WEBHOOK_URL') else None,
                                 protected=priority.enabled())

            if os.getenv("GITHUB_EVENT_NAME") == "schedule" and new_daily_prices():
                from .daily_price_schedule import tick
                from .daily_price_publisher import prepare, publish
                # The official price warning is fixed to one minute; the
                # conference sequence can use the surrounding safe windows.
                outcome = tick(snapshot, now, root=STATE.parent, clock=live_clock,
                               prepare=prepare, publish=publish, cooldown=blocked_until)
                if outcome is not None:
                    write_state(REPORT, outcome)
                    print("SCHEDULED PUBLISH REPORT " + json.dumps(outcome, ensure_ascii=False))
                    return 0
            if priority.enabled():
                priority_pass_at = live_clock()
                outcome = process_gameweek_priority(snapshot, priority_pass_at, clock=live_clock, run_press=run_press)
                if outcome is not None:
                    priority.reserve_regular_window(priority_pass_at, outcome, read_state, write_state,
                                                    STATE / 'deadline_reservations.json')
                    write_state(REPORT, outcome)
                    print("SCHEDULED PUBLISH REPORT " + json.dumps(outcome, ensure_ascii=False))
                    return 0
            elif run_press():
                try:
                    observe_during_deferral(snapshot)
                except (RuntimeError, ValueError, OSError) as error:
                    print('Price ownership research: ' + failure_reason(error))
                    return 1
                print("Matchday press roundup has publication priority on this pass")
                return 0
            if (priority.enabled() and os.getenv("GITHUB_EVENT_NAME") == "schedule"
                    and os.getenv("GITHUB_REF") == "refs/heads/main"):
                from .deadline_market import tick as market_tick
                market = market_tick(snapshot, live_clock(), STATE.parent, read_state(STATE_FILE),
                                     TelegramClient, DiscordWebhookClient, clock=live_clock)
                if market is not None:
                    write_state(REPORT, market)
                    return 0
            # Keep overnight advance research independent of publishing.
            # A matching cached result must not short-circuit the dispatcher.
            if not allowed(now) and not protected_research_due(now):
                prepared, failed = prepare_weekly_research(snapshot, now)
                if prepared:
                    record_price_ownership(snapshot, read_state(STATE_FILE))
                    return int(failed)
                press_error = press_error or failed
        except (RuntimeError, ValueError, OSError) as error:
            print('Matchday press check: ' + failure_reason(error))
            press_error = True
            from . import deadline_priority as priority
            if snapshot is not None and priority.enabled():
                current = datetime.now(timezone.utc)
                reservation = priority.focus(snapshot, current, read_state(priority.PRESS_STATE), read_state(STATE_FILE))
                if reservation:
                    outcome = priority.report(current, reservation, reason=failure_reason(error))
                    priority.reserve_regular_window(current, outcome, read_state, write_state,
                                                    STATE / 'deadline_reservations.json')
                    write_state(REPORT, outcome)
                    return 1
    from contextlib import nullcontext
    from . import deadline_priority as priority
    from .publishing_window import before_cutoff
    edge = None
    if snapshot is not None and priority.enabled():
        edge = priority.next_reservation(snapshot, datetime.now(timezone.utc), read_state(priority.PRESS_STATE))
    with before_cutoff(edge) if edge is not None else nullcontext():
        result = run(cron=os.getenv('SCHEDULED_CRON') or None, snapshot=snapshot)
    if edge is not None and result.get('queue_enumerated'):
        upcoming = (result.get('next_due') or {}).get('trigger')
        if not upcoming or datetime.fromisoformat(upcoming) > edge:
            result['next_due'] = {'post': 'press-roundup-reservation', 'trigger': edge.isoformat()}
            write_state(REPORT, result)
    if snapshot is not None and os.getenv('GITHUB_EVENT_NAME') in ('schedule', 'push', 'workflow_dispatch'):
        now = datetime.now(timezone.utc)
        if allowed(now) and weekly_catchup_safe(result, now):
            _, failed = prepare_weekly_research(snapshot, now)
            press_error = press_error or failed
    return int(bool(press_error or result.get('source_error') or result.get('posts_failed') or
                    result.get('posts_retry_pending')))


if __name__ == '__main__':
    raise SystemExit(main())
