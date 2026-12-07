from datetime import datetime, timezone
from types import SimpleNamespace
from unittest import TestCase, mock

from vortex.fdr_reference import public_schedule as public, schedule

NOW = datetime(2026, 12, 7, 17, 45, tzinfo=timezone.utc)
ROSTER = (
    ('BOU', 'Bournemouth', 'AFC Bournemouth', '349'), ('ARS', 'Arsenal', 'Arsenal', '359'),
    ('AVL', 'Aston Villa', 'Aston Villa', '362'), ('BRE', 'Brentford', 'Brentford', '337'),
    ('BHA', 'Brighton', 'Brighton & Hove Albion', '331'), ('CHE', 'Chelsea', 'Chelsea', '363'),
    ('COV', 'Coventry', 'Coventry City', '388'), ('CRY', 'Crystal Palace', 'Crystal Palace', '384'),
    ('EVE', 'Everton', 'Everton', '368'), ('FUL', 'Fulham', 'Fulham', '370'),
    ('HUL', 'Hull', 'Hull City', '306'), ('IPS', 'Ipswich', 'Ipswich Town', '373'),
    ('LEE', 'Leeds', 'Leeds United', '357'), ('LIV', 'Liverpool', 'Liverpool', '364'),
    ('MCI', 'Man City', 'Manchester City', '382'), ('MUN', 'Man Utd', 'Manchester United', '360'),
    ('NEW', 'Newcastle', 'Newcastle United', '361'), ('NFO', "Nott'm Forest", 'Nottingham Forest', '393'),
    ('SUN', 'Sunderland', 'Sunderland', '366'), ('TOT', 'Spurs', 'Tottenham Hotspur', '367'),
)
TEAMS = [{'short_name': code, 'name': name} for code, name, _, _ in ROSTER]
CONFIG = {'allowed_types': ['EUROPE','FA_CUP','LEAGUE_CUP','BREAK','INTERNATIONAL'],
          'feed_url_env': 'FPL_FDR_SCHEDULE_URL', 'max_feed_age_hours': 24}


def directory():
    return {'sports': [{'slug': 'soccer', 'leagues': [{'id':'700','slug':'eng.1', 'teams':[
        {'team':{'id': id_, 'displayName': name}} for _, _, name, id_ in ROSTER
    ]}]}]}


def match(id_, start, home, away, *, kind='scheduled', neutral=False):
    name, state, completed = {
        'scheduled': ('STATUS_SCHEDULED','pre',False),
        'live': ('STATUS_IN_PROGRESS','in',False),
        'final': ('STATUS_FULL_TIME','post',True),
        'withdrawn': ('STATUS_POSTPONED','post',False),
        'tbd': ('STATUS_SCHEDULED','pre',False),
    }[kind]
    status = {'type': {'name': name, 'state': state, 'completed': completed}}
    comp = {'id':id_, 'date':start, 'status': status, 'neutralSite':neutral,
            'competitors':[{'homeAway': venue, 'team': {'id': team_id, 'displayName': team_name}}
                           for venue, (team_id, team_name) in [('home', home), ('away', away)]]}
    if kind == 'tbd':
        comp['dateValid'] = False
    return {'id':id_, 'date':start, 'status':status,'competitions':[comp]}


def listing(id_, day, club='AVL', opponent='Paris Saint-Germain', *, status='scheduled'):
    return {'id':id_, 'type':'EUROPE', 'competition_code':'UCL', 'team_codes':[club],
            'start_utc':day, 'opponent':opponent, 'venue':'H',
            'source':'https://example.test/fixtures', 'status':status}


class Stub:
    def __init__(self, boards=None, *, maintained=None, bad_directory=False):
        self.boards = boards or {}
        self.maintained = maintained
        self.bad_directory = bad_directory
        self.calls = []

    def feed(self, name, url, kind, validate, *, params=None, allow_stale=True):
        self.calls.append((name, url, params, allow_stale))
        if name == 'schedule':
            data = self.maintained
        elif name == 'schedule_espn_pl_teams':
            data = directory()
            if self.bad_directory:
                data['sports'][0]['leagues'][0]['teams'].pop()
        else:
            slug = url.split('/')[-2]
            tag = (slug, params['dates'])
            if self.boards.get(tag) is None and tag in self.boards:
                raise RuntimeError('Public 403; no retry through another endpoint')
            league_id = public.COMPETITIONS[slug][0]
            data = {'leagues':[{'id':league_id,'slug':slug}],
                    'events': self.boards.get(tag, [])}
        validate(data)
        return SimpleNamespace(data=data, stale=False, as_of_utc=NOW.isoformat())


class PublicScheduleTests(TestCase):
    def test_real_identity_status_and_dates_are_required(self):
        villa, psg = ('362', 'Aston Villa'), ('160', 'Paris Saint-Germain')
        arsenal, liverpool = ('359','Arsenal'), ('364','Liverpool')
        stub = Stub({
            ('uefa.champions','202612'): [
                match('1','2026-12-08T20:00Z',villa,psg),
                match('2','2026-12-03T20:00Z',arsenal,liverpool,kind='final',neutral=True),
                match('3','2026-12-04T20:00Z',villa,psg),
                match('4','2026-12-05T20:00Z',villa,psg,kind='live'),
                match('5','2026-12-09T20:00Z',('9999','Aston Villa'),psg),
                match('6','2026-12-09T20:00',villa,psg),
                match('7','2026-12-09T20:00Z',villa,psg,kind='tbd'),
                match('8','2026-12-09T20:00Z',villa,('999','TBD')),
                match('9','2026-12-09T20:00Z',villa,psg,kind='final'),
                match('10','2026-12-10T20:00Z',villa,psg,kind='withdrawn'),
            ],
            ('uefa.europa','202612'): None,
            ('uefa.europa.conf','202612'): [
                match('11','2026-12-10T20:00Z',('701','Strasbourg'),('393','Nottingham Forest')),
            ],
        })
        result = public.collect_public(stub, TEAMS, NOW)
        found = {(e['source_event_id'], e['team_codes'][0], e['status'], e['venue'])
                 for e in result['events']}
        self.assertEqual(found, {('1','AVL','scheduled','H'),('2','ARS','final','N'),
                                 ('2','LIV','final','N'),('11','NFO','scheduled','A')})
        self.assertEqual([e['source_event_id'] for e in result['withdrawn_events']], ['10'])
        self.assertNotIn('202612',result['source_status']['UEL']['available_months'])
        self.assertTrue(all(not allow_stale for _, _, _, allow_stale in stub.calls))
        self.assertTrue(all(e['source'].startswith(public.BASE) and
                            e['start_utc'].endswith('+00:00') for e in result['events']))
        self.assertEqual({slug for slug in public.COMPETITIONS},
                         {url.split('/')[-2] for _, url, _, _ in stub.calls if url.endswith('/scoreboard')})

    def test_board_with_wrong_team_directory_never_matches_name_only(self):
        stub = Stub(bad_directory=True)
        found = public.collect_public(stub,TEAMS,NOW)
        self.assertEqual(found['events'],[])
        self.assertEqual(found['source_status'],{'directory':'unavailable'})
        self.assertEqual(len(stub.calls),1)

    def test_maintained_priority_careful_partial_merge_and_explicit_withdrawals(self):
        kickoff = '2026-12-08T20:00:00+00:00'
        preferred = listing('maintained', kickoff)
        known_cancel = listing('known-cancel', '2026-12-09T20:00:00+00:00', 'ARS', 'AC Milan')
        unverified = listing('old-scheduled','2026-12-04T20:00:00+00:00')
        data = {'events':[preferred], 'as_of_utc':NOW.isoformat(), 'complete_club_coverage':[]}
        stub = Stub(maintained=data, boards={
            ('uefa.champions','202612'): [
                match('1',kickoff,('362','Aston Villa'),('160','Paris Saint-Germain')),
                match('2','2026-12-09T20:00Z',('359','Arsenal'),('123','AC Milan'),kind='withdrawn'),
                match('2','2026-12-11T20:00Z',('359','Arsenal'),('123','AC Milan')),
            ],
        })
        # The duplicated provider IDs within one response are malformed; a fresh
        # response has distinct IDs while the same opponents can be rescheduled.
        stub.boards[('uefa.champions','202612')][-1]['id'] = '3'
        stub.boards[('uefa.champions','202612')][-1]['competitions'][0]['id'] = '3'
        with mock.patch.dict('os.environ', {'FPL_FDR_SCHEDULE_URL':'https://example.test/fixtures'}), \
                mock.patch.object(schedule,'_odds_events',return_value={
                    'events':[known_cancel], 'complete_club_coverage':[], 'source_status':{}}):
            result, label = schedule.collect(stub,TEAMS,NOW,CONFIG)
        self.assertEqual([row['id'] for row in result['events']], ['maintained','espn:uefa.champions:3:ARS'])
        self.assertIn('coverage incomplete',label)
        self.assertEqual(result['complete_club_coverage'],[])
        recent = listing('recent-final','2026-12-05T20:00:00+00:00','MCI','Benfica',status='final')
        canceled = {**known_cancel,'id':'old-past-cancel','start_utc':'2026-12-05T20:00:00+00:00',
                    'status':'final'}
        result['withdrawn_events'].append({**canceled,'id':'matched-cancel','status':'withdrawn'})
        retained, count = schedule.recent_listings(result,[unverified,recent,canceled],TEAMS,NOW,CONFIG)
        self.assertEqual(count,1)
        self.assertEqual(retained['events'][-1]['id'],'recent-final')

    def test_explicit_complete_maintained_coverage_does_not_need_public_feed(self):
        coverage = [{'team_code':t['short_name'],'from_utc':'2026-11-01T00:00:00+00:00',
                     'through_utc':'2027-03-01T00:00:00+00:00','source':'verified'} for t in TEAMS]
        data = {'events':[],'as_of_utc':NOW.isoformat(), 'complete_club_coverage':coverage}
        stub = Stub(maintained=data)
        with mock.patch.dict('os.environ', {'FPL_FDR_SCHEDULE_URL':'https://example.test/fixtures'}):
            result, _ = schedule.collect(stub,TEAMS,NOW,CONFIG)
        self.assertEqual(result['complete_club_coverage'],coverage)
        self.assertEqual(len(stub.calls),1)
