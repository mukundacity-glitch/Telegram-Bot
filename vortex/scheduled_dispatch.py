"""Process the due Telegram queue in trigger order on each existing heartbeat."""
from __future__ import annotations

import json
from collections import Counter
from datetime import datetime, timedelta, timezone

from .delivery_policy import telegram_only, complete as delivery_complete, uncertain as delivery_uncertain, discord_transport, required_platforms
from .autonomous_content import Evidence
from .autonomous_runner import run as run_editions, STATE_FILE
from .autonomous_schedule import (
    ET, SLOTS, catchup_slots, eligible_on, publication_key, retryable, season_id, slot_start,
    special_triggers, SERIES, EVENING_WATCH_SLOTS, weekly_analysis_slot, schedule_catalogue,
)
from .graphic_numbers import UPDATED_POSTS, refreshed_only
from .bot import STATE, read_state, write_state, run as run_legacy
from .fpl import collect_snapshot
from .outbox import RECEIPTS, STATUS as OUTBOX_STATUS, queued_files, run as run_outbox
from .publishing_window import OPEN_MINUTE, WINDOW_LABEL, allowed, publishing_date
from .queue_retry import ATTEMPTS, failure_reason, retry_source
from .daily_price_schedule import enabled as new_daily_prices
from .schedule import CHIP_SLOTS, NOTEBOOK_SLOTS, SLOT_CRONS, WEEKLY_DUAL_BOARDS, legacy_slots
from .telegram_spacing import DeliveryDeferred, blocked_until, enabled as spacing_enabled
from .unified_runner import PENDING as NEWS_PENDING, RECEIPTS as NEWS_RECEIPTS, run as run_news

REPORT = STATE / 'scheduled_dispatch_status.json'
AUDIT = STATE / 'publishing_audit.json'
LEGACY = STATE / 'scheduled_legacy_attempts.json'
FIRST_RUN_NEWS_MINUTE = 43
LEGACY_RECEIPTS = STATE / 'deliveries.json'


def legacy_route_active(name, when):
    """Match the real legacy publisher, leaving native editions to its queue."""
    if name == 'price-prediction':
        return False
    if name not in UPDATED_POSTS:
        return not refreshed_only()
    from .fixture_dispatch import ANCHORED, live_enabled
    return not live_enabled(when) or UPDATED_POSTS.index(name)+1 in ANCHORED


def legacy_jobs(now, ledger, checks):
    local = now.astimezone(ET)
    for name, (hour, minute) in legacy_slots(local).items():
        if not legacy_route_active(name, now):
            continue
        trigger = local.replace(hour=hour, minute=minute, second=0, microsecond=0)
        key = f'{local.date()}:{name}'
        check = checks.get(key, {})
        if trigger > now or not retryable(check):
            continue
        if name in CHIP_SLOTS:
            from .chip_pitch_delivery import prepared_for
            if not prepared_for(name, now, LEGACY_RECEIPTS.parent):
                continue  # Do not spend attempts while the isolated renderer is still working.
        related = [v for k, v in ledger.items() if k == key or k.startswith(key + ':GW')]
        if any(v.get('delivered') for v in related):
            original = ledger.get(key, {})
            # Only a *known* partial Sunday board attempt can finish Discord. Pending
            # acceptance still requires reconciliation; never resend Telegram.
            if not (not telegram_only() and name in WEEKLY_DUAL_BOARDS and check.get('status') == 'held'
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
    from .unified_runner import rotation_due, rotation_target
    trigger, lane, key, payload = job
    if expiring_job(job, now):
        if lane == 'news' and rotation_due(now):
            expiry = rotation_target(now) + timedelta(minutes=30)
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
    for trigger, file in (() if refreshed_only() else queued_files(now)):
        prior = outbox_state.get(file.name, {})
        if prior.get('status') == 'delivered' or prior.get('attempts', 0) >= ATTEMPTS:
            continue
        if f'outbox/{file.name}' not in owned_files:
            jobs.append((trigger, 'outbox', file.name, file))
    from .wednesday_slots import active as refreshed_wed
    from .thursday_slots import active as refreshed_thu, replaced_legacy_edition
    from .friday_slots import active as refreshed_fri
    jobs = [job for job in jobs if job[1] != 'editorial' or (job[3].edition != 'price-prediction' and not replaced_legacy_edition(job[3], now))]
    if refreshed_thu(now) or refreshed_fri(now):
        jobs = [job for job in jobs if job[1] == 'legacy' or (job[1] == 'editorial' and job[3].edition == 'value-board')]
        pending = []
    if refreshed_wed(now):
        from .unified_runner import rotation_due
        # A finished Wednesday has five regular posts, not legacy extras.
        # Press/Value and both price jobs are handled by the priority dispatcher.
        jobs = [job for job in jobs if job[1] == 'legacy' or (job[1] == 'editorial' and job[3].edition == 'value-board') or (job[1] == 'news' and rotation_due(now))]
        pending = []
    if refreshed_only():
        # The live fixture dispatcher owns #13 recovery independently of the
        # older weekday filters. Never dispatch that lane twice in one pass.
        from .fixture_dispatch import live_enabled
        jobs = [job for job in jobs if job[1] == 'legacy' or
                (job[1] == 'news' and not live_enabled(now) and rotation_due(now))]
        pending = []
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

    # Wake only for candidates the active dispatcher can actually select.
    # In numbered-only mode, legacy editorial slots would otherwise shadow
    # the next native fixture or protected publisher with a no-op heartbeat.
    numbered_only = refreshed_only()
    upcoming = []
    if not numbered_only and not (refreshed_wed(now) or refreshed_thu(now) or refreshed_fri(now)):
        upcoming = [upcoming_editorial(slot, slot_start(slot, now))
                    for slot in (*SLOTS, *daily_slots(now)) if slot_start(slot, now) > now
                    and eligible_on(slot, now)]
    for name, (hour, minute) in legacy_slots(local).items():
        trigger = local.replace(hour=hour, minute=minute, second=0, microsecond=0)
        if trigger > now and legacy_route_active(name, trigger):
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
    from .unified_runner import rotation_target
    rotation_at = rotation_target(now)
    if rotation_at and rotation_at > now:
        upcoming.append({'post': 'rotation-planner', 'trigger': rotation_at.isoformat()})
    if not upcoming:
        tomorrow = local + timedelta(days=1)
        if not numbered_only:
            upcoming = [upcoming_editorial(slot, slot_start(slot, tomorrow))
                        for slot in SLOTS if slot_start(slot, tomorrow) > now
                        and eligible_on(slot, tomorrow)]
        for name, (hour, minute) in legacy_slots(tomorrow).items():
            trigger = tomorrow.replace(hour=hour, minute=minute, second=0, microsecond=0)
            if legacy_route_active(name, trigger):
                upcoming.append({'post': name, 'trigger': trigger.isoformat()})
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
        if not timestamp or datetime.fromisoformat(timestamp) < started_at:
            return 0
        # The fixture dispatcher reports the remaining numbered editions as
        # pending rows rather than the legacy next_due field. Use that existing
        # plan only to wake the runner; the next pass revalidates every send.
        if not next_due and report.get('status') == 'fixture-published' and report.get('queue_enumerated'):
            candidates = []
            for item in report.get('pending', []):
                if item.get('status') != 'planned' or item.get('reason') or not item.get('at'):
                    continue
                try:
                    planned = datetime.fromisoformat(item['at'])
                except (TypeError, ValueError):
                    continue
                if planned.tzinfo is None or planned.astimezone(ET).date() != local.date():
                    continue
                candidates.append(planned)
            if candidates:
                next_due = min(candidates).isoformat()
        if not next_due:
            return 0
        target = max(datetime.fromisoformat(next_due), cooldown or now)
    delay = (target.astimezone(timezone.utc) - now.astimezone(timezone.utc)).total_seconds()
    same_day = not allowed(now) or publishing_date(target) == publishing_date(now)
    wake = target.astimezone(timezone.utc) + timedelta(seconds=1)
    if 0 < delay <= 65 * 60 and same_day and allowed(wake):
        return int(delay) + 1
    return 0


# The workflow already has a 100-minute elapsed-time polling budget.
# Recheck source-sensitive lanes while waiting for ordinary editions rather
# than exiting merely because their planned times are more than an hour apart.
HEARTBEAT_GAP = timedelta(minutes=15)
HEARTBEAT_HORIZON = timedelta(minutes=100)


def next_protected_check(snapshot, now):
    """Only calculate wakeups; the existing protected publishers authorize sends."""
    from .daily_price_schedule import WARNING_LEAD, PREPARE_LEAD, RESERVE
    from .daily_price_data import _clock
    from .price_prediction_board import RequiredInput
    from .fixture_dispatch import live_enabled
    from .fpl import upcoming_deadline
    targets = []
    local = now.astimezone(ET)
    if new_daily_prices():
        morning = local.replace(hour=7 if live_enabled(now) else 5,
                                minute=0, second=0, microsecond=0)
        targets.extend((morning-timedelta(minutes=10), morning))
    if refreshed_only() and live_enabled(now):
        try:
            deadline = upcoming_deadline(snapshot)
            if deadline is not None:
                targets.extend((deadline-timedelta(minutes=105),
                                deadline-timedelta(minutes=60)))
        except (AttributeError, TypeError, ValueError, KeyError):
            pass
    return min((t for t in targets if t > now and allowed(t)), default=None)


def with_protected_wake(report, snapshot, now):
    target = next_protected_check(snapshot, now)
    if target is not None:
        report["next_protected_check"] = target.isoformat()
    return report


def production_followup_wait(report, now, started_at, cooldown=None):
    """Bounded wakeups across the whole week; no changes to delivery eligibility."""
    if not allowed(now):
        return followup_wait(report, now, started_at, cooldown)
    try:
        stamp = datetime.fromisoformat(report.get("at") or "")
    except (TypeError, ValueError):
        return 0
    if stamp.tzinfo is None or stamp < started_at:
        return 0

    # Preparation and reservation are not sends. Wake at the protected clock
    # even during the send cooldown; the publisher retains its own fence.
    protected = report.get("status") in (
        "price-reserved", "fixture-final-odds-reserved")
    candidates = []
    raw = (report.get("next_due") or {}).get("trigger")
    if raw:
        try:
            due = datetime.fromisoformat(raw)
            if due.tzinfo is not None:
                candidates.append(max(due, cooldown or now) if not protected else due)
        except (TypeError, ValueError):
            pass
    else:
        try:
            delay = followup_wait(report, now, started_at, None if protected else cooldown)
        except (TypeError, ValueError):
            delay = 0
        if delay:
            candidates.append(now+timedelta(seconds=delay-1))
    raw = report.get("next_protected_check")
    if raw:
        try:
            target = datetime.fromisoformat(raw)
            if target.tzinfo is not None and target > now:
                candidates.append(target)
        except (TypeError, ValueError):
            pass
    targets = [t for t in candidates
               if t-now <= HEARTBEAT_HORIZON and publishing_date(t) == publishing_date(now)
               and allowed(t)]
    if not targets:
        return 0
    target = min(targets)
    if target <= now:
        # The previous attempt overran a wakeup or an ordinary slot is overdue.
        # Never busy-loop; another fresh pass can revalidate the queue.
        if not (report.get("fixture_pending_count") or protected):
            return 0
        target = now+timedelta(minutes=5)
    if not allowed(target):
        return 0
    return min(int((target-now).total_seconds())+1, int(HEARTBEAT_GAP.total_seconds()))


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


def market_edition(snapshot, now, telegram, discord):
    from .deadline_market import tick
    return tick(snapshot, now, STATE.parent, read_state(STATE_FILE),
                telegram, discord, clock=lambda: datetime.now(timezone.utc))


def transfer_edition(snapshot, now, telegram, discord):
    from .winter_transfers import tick
    return tick(snapshot, now, STATE.parent, telegram, discord,
                clock=lambda: datetime.now(timezone.utc))


def rotation_recovery_tick(snapshot,now,*,clock):
    """Run the live #13 lane independently of legacy Wednesday-only filters."""
    from .unified_runner import rotation_action, rotation_priority_clear, prepare_rotation_research
    action = rotation_action(snapshot,now)
    if action == "research":
        prepare_rotation_research(snapshot,now,clock=clock)
        return None  # Read-only preparation must not displace a due send.
    if action != "publish" or blocked_until(now) or not rotation_priority_clear(snapshot,now,STATE):
        return None
    rows = []
    try:
        result = run_news(now=now,snapshot=snapshot,drain=True,pending_only=False,
                          audit_rows=rows,live_clock=clock)
    except DeliveryDeferred:
        return None
    except (RuntimeError,ValueError,KeyError,TypeError,OSError) as error:
        return {"status":"rotation-held","at":now.isoformat(),"new_posts":0,
                "posts_failed":1,"posts_retry_pending":1,"reason":failure_reason(error),
                "next_due":{"post":"rotation-planner","trigger":(now+timedelta(minutes=20)).isoformat()}}
    if not result.get("sent") and not rows:
        return None
    return {"status":"rotation-published" if result.get("sent") else "rotation-held",
            "at":now.isoformat(),"new_posts":result.get("sent",0),"posts_processed":len(rows),
            "posts_failed":0,"posts_retry_pending":int(not result.get("sent")),
            "next_due":{"post":"rotation-planner","trigger":(now+timedelta(minutes=45 if result.get("sent") else 20)).isoformat()}}


def main():
    import os
    import sys
    if len(sys.argv) == 3 and sys.argv[1] == '--followup-wait':
        now = datetime.now(timezone.utc)
        started = datetime.fromtimestamp(int(sys.argv[2]), timezone.utc)
        print(production_followup_wait(read_state(REPORT), now, started, blocked_until(now)))
        return 0
    snapshot = None
    fixture_report = None
    press_error = False
    if os.getenv('GITHUB_EVENT_NAME') in ('schedule', 'push', 'workflow_dispatch'):
        from .matchday_press import run as press_run
        from .telegram import TelegramClient
        from .syndication import DiscordWebhookClient
        try:
            snapshot = retry_source(collect_snapshot)
            now = datetime.now(timezone.utc)
            if os.getenv("FPL_FIXTURE_PLAN_SHADOW", "").lower() == "true":
                from .fixture_schedule import received_from_journals, write_preview
                try:
                    plan = write_preview(snapshot, STATE.parent / "output" / "fixture-plan.json",
                                         now=now, confirmed_sent=received_from_journals(STATE))
                    print("FIXTURE PLAN (read-only): " + json.dumps({
                        k: plan[k] for k in ("cycle_start","match_counts","held")
                    }))
                except (OSError, ValueError, TypeError, KeyError) as error:
                    print("Fixture preview held: " + failure_reason(error))
            # Read-only price baseline collection pending the two approved
            # graphics. No queue entry or transport is created here.
            from .daily_price_observer import observe as observe_daily_prices
            try:
                observe_daily_prices(snapshot, now, STATE / "daily_price_evidence.json")
            except (OSError, ValueError, TypeError, KeyError) as error:
                print("Daily price evidence: " + failure_reason(error))
            if not refreshed_only() and press_run(snapshot, now, read_state, write_state, TelegramClient,
                         live_clock=lambda: datetime.now(timezone.utc),
                         discord_factory=DiscordWebhookClient if not telegram_only() and os.getenv('DISCORD_WEBHOOK_URL') else None):
                try:
                    observe_during_deferral(snapshot)
                except (RuntimeError, ValueError, OSError) as error:
                    print('Price ownership research: ' + failure_reason(error))
                    return 1
                print('Matchday press roundup has publication priority on this pass')
                return 0
            # Final odds must not lose its pre-deadline slot to the new
            # 07:00 confirmed-price post. The exact later price-warning
            # minute remains unchanged.
            from .fixture_dispatch import live_enabled
            from .deadline_market import fixture_hours
            from .fpl import upcoming_deadline
            if (refreshed_only() and live_enabled(now) and fixture_hours(now)
                    and os.getenv("GITHUB_REF")=="refs/heads/main"):
                end=upcoming_deadline(snapshot)
                if end is not None and timedelta(minutes=60)<end-now<=timedelta(minutes=105):
                    try:
                        result=market_edition(snapshot,now,TelegramClient,DiscordWebhookClient)
                    except (RuntimeError,ValueError,OSError,TypeError,KeyError,DeliveryDeferred):
                        result=None
                    if not result:
                        result={"status":"fixture-final-odds-reserved","at":now.isoformat(),
                                "new_posts":0,"next_due":{"trigger":(end-timedelta(hours=1)).isoformat()}}
                    with_protected_wake(result, snapshot, now)
                    write_state(REPORT,result)
                    print("FIXTURE FINAL ODDS " + json.dumps(result,ensure_ascii=False))
                    return 0
            if os.getenv("GITHUB_EVENT_NAME") in ("schedule", "workflow_dispatch") and new_daily_prices():
                from .daily_price_schedule import tick
                from .daily_price_publisher import prepare, publish
                outcome = tick(snapshot, now, root=STATE.parent, clock=lambda: datetime.now(timezone.utc),
                               prepare=prepare, publish=publish, cooldown=blocked_until)
                if outcome is not None:
                    with_protected_wake(outcome, snapshot, now)
                    write_state(REPORT, outcome)
                    print("SCHEDULED PUBLISH REPORT " + json.dumps(outcome, ensure_ascii=False))
                    return 0
            if refreshed_only() and os.getenv("GITHUB_REF") == "refs/heads/main":
                for name, tick in (("Market forecast", market_edition), ("Confirmed transfer", transfer_edition)):
                    try:
                        outcome = tick(snapshot, datetime.now(timezone.utc), TelegramClient, DiscordWebhookClient)
                    except (RuntimeError, ValueError, OSError, KeyError, TypeError, DeliveryDeferred) as error:
                        print(name + " held: " + failure_reason(error))
                        continue
                    if outcome is not None:
                        with_protected_wake(outcome, snapshot, datetime.now(timezone.utc))
                        write_state(REPORT, outcome)
                        return 0
            from .fixture_dispatch import tick as fixture_tick, live_enabled
            live_at = datetime.now(timezone.utc)
            live_dispatch = (refreshed_only() and live_enabled(live_at)
                             and os.getenv("GITHUB_REF") == "refs/heads/main")
            if live_dispatch:
                try:
                    rotation = rotation_recovery_tick(snapshot,live_at,clock=lambda:datetime.now(timezone.utc))
                except (RuntimeError,ValueError,KeyError,TypeError,OSError) as error:
                    print("Rotation recovery held: " + failure_reason(error))
                    rotation = None
                if rotation is not None:
                    with_protected_wake(rotation,snapshot,live_at)
                    write_state(REPORT,rotation)
                    print("ROTATION RECOVERY REPORT " + json.dumps(rotation,ensure_ascii=False))
                    return int(bool(rotation.get("posts_failed") or rotation.get("posts_retry_pending")))
            if live_dispatch:
                def publish_native(key, source, at, audit):
                    selected = next(cron for cron, k in SLOT_CRONS.items() if k==key)
                    return run_legacy("auto", selected, snapshot=source, now=at, audit=audit)
                record = STATE / "fixture_dispatch_attempts.json"
                result = fixture_tick(snapshot, live_at, STATE, read_state(record),
                                      publish=publish_native, save=lambda rows:write_state(record,rows),
                                      cooldown=blocked_until, advance=True,
                                      protected_at=next_protected_check(snapshot, live_at))
                if result["status"] != "fixture-queue-clear":
                    with_protected_wake(result, snapshot, live_at)
                    write_state(REPORT, result)
                    print("FIXTURE DISPATCH REPORT " + json.dumps(result, ensure_ascii=False))
                    return result.get("exit",0)
                fixture_report = result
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
    result = run(cron=os.getenv('SCHEDULED_CRON') or None, snapshot=snapshot)
    if fixture_report is not None:
        for field in ("fixture_pending", "fixture_pending_count", "fixture_overdue"):
            result[field] = fixture_report[field]
        fixture_due = fixture_report.get("next_due")
        legacy_due = result.get("next_due")
        if fixture_due and (not legacy_due or not legacy_due.get("trigger") or
                datetime.fromisoformat(fixture_due["trigger"]) < datetime.fromisoformat(legacy_due["trigger"])):
            result["next_due"] = fixture_due
        if result.get("status") == "no-new-verified-content" and result["fixture_overdue"]:
            result["status"] = "fixture-backlog"
        with_protected_wake(result, snapshot, datetime.now(timezone.utc))
        write_state(REPORT, result)
        print("FIXTURE QUEUE REPORT " + json.dumps(result, ensure_ascii=False))
    if snapshot is not None and os.getenv('GITHUB_EVENT_NAME') in ('schedule', 'push', 'workflow_dispatch'):
        now = datetime.now(timezone.utc)
        prepared = False
        if allowed(now) and weekly_catchup_safe(result, now):
            prepared, failed = prepare_weekly_research(snapshot, now)
            press_error = press_error or failed
        if (not prepared and not press_error and not protected_research_due(now)
                and os.getenv("GITHUB_EVENT_NAME") == "schedule"
                and os.getenv("GITHUB_REF") == "refs/heads/main"
                and os.getenv("FPL_OFFICIAL_NEWS_ENABLED", "").lower() == "true"):
            from .official_news_alerts import tick as news_tick
            try:
                outcome = news_tick(snapshot, now, result, STATE.parent,
                                    clock=lambda: datetime.now(timezone.utc),
                                    cooldown=blocked_until, telegram_factory=TelegramClient)
                if outcome:
                    result.update(outcome)
                    write_state(REPORT, result)
                    print("OFFICIAL NEWS REPORT " + json.dumps(outcome))
            except (RuntimeError, ValueError, OSError, KeyError, TypeError, DeliveryDeferred) as error:
                print("Official news held: " + failure_reason(error))
                result["official_news_error"] = failure_reason(error)
                write_state(REPORT, result)
                press_error = True
    return int(bool(press_error or result.get('source_error') or result.get('posts_failed') or
                    result.get('posts_retry_pending')))


if __name__ == '__main__':
    raise SystemExit(main())
