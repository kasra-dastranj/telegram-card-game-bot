"""Calendar leaderboards with atomic shared-rank weekly/monthly settlement."""
import json
import sqlite3
from contextlib import closing
from datetime import date, datetime, timedelta, timezone
from systems.progression_config import config_in, period_bounds, enabled_in
from systems.leaderboard_calendar import bounds, period_label, TEHRAN
from systems.reward_ledger import apply_in
from systems.player_identity import TELEGRAM_SYSTEM_IDS


def leaderboard_in(conn,start=None,end=None,limit=100):
    if start is None:
        rows=conn.execute("SELECT user_id,total_score FROM players WHERE total_score>0 ORDER BY total_score DESC,user_id").fetchall()
    else:
        # Legacy history is retained in the first v2 calendar window, not copied or reset.
        rows=conn.execute("SELECT user_id,SUM(score_gained) FROM fight_history WHERE score_gained>0 AND julianday(fought_at)>=julianday(?) AND julianday(fought_at)<julianday(?) GROUP BY user_id HAVING SUM(score_gained)>0 ORDER BY SUM(score_gained) DESC,user_id",(start.isoformat(),end.isoformat())).fetchall()
    rows=[(user,score) for user,score in rows if user>0 and user not in TELEGRAM_SYSTEM_IDS]
    result = []
    previous_score = None
    for position, (user, score) in enumerate(rows, 1):
        if score != previous_score:
            rank = position
            previous_score = score
        if rank > limit:
            break
        player=conn.execute('SELECT username,first_name,total_score FROM players WHERE user_id=?',(user,)).fetchone()
        count=conn.execute('SELECT COUNT(*) FROM player_cards WHERE user_id=?',(user,)).fetchone()[0]
        result.append({'user_id':user,'username':player[0],'first_name':player[1],'total_score':player[2],'period_score':score,'card_count':count,'rank':rank})
    return result


def _unpaid_start(conn, period, start, end):
    """Prevent re-paying days already settled under the old Monday/Gregorian calendar."""
    earliest = (start.astimezone(TEHRAN).date() - timedelta(days=31)).isoformat()
    latest = end.astimezone(TEHRAN).date().isoformat()
    keys = [row[0] for row in conn.execute(
        'SELECT period_key FROM leaderboard_settlements WHERE period_type=? AND period_key>=? AND period_key<?',
        (period, earliest, latest))]
    if period == 'weekly' and conn.execute("SELECT 1 FROM sqlite_master WHERE name='weekly_reward_batches'").fetchone():
        keys += [row[0] for row in conn.execute('SELECT period_key FROM weekly_reward_batches WHERE period_key>=? AND period_key<?',
                                                (earliest, latest))]
    for key in set(keys):
        try:
            day = date.fromisoformat(key)
        except ValueError:
            continue
        if (period == 'weekly' and day.weekday() == 5) or (period == 'monthly' and day.day != 1):
            continue
        _, paid_until, _ = period_bounds({'week_start':0, 'timezone':'Asia/Tehran'}, period,
                                         datetime.combine(day, datetime.min.time(), TEHRAN))
        if paid_until > start:
            start = paid_until
    return start


class ProgressionLeaderboard:
    def __init__(self,db):self.db=db
    def view(self,period='weekly',limit=10):
        with closing(sqlite3.connect(self.db.db_path)) as conn:
            start,end,_=bounds(period)
            if period in ('weekly', 'monthly'):
                start = _unpaid_start(conn, period, start, end)
            return leaderboard_in(conn,start,end,limit)

    def settle(self,period,now=None):
        if period not in ('weekly','monthly'):raise ValueError('period_not_payable')
        now=now or datetime.now(timezone.utc)
        with closing(sqlite3.connect(self.db.db_path,timeout=30)) as conn,conn:
            conn.execute('BEGIN IMMEDIATE')
            if not enabled_in(conn):raise ValueError('progression_v2_disabled')
            version,config=config_in(conn)
            current_start,_,_=bounds(period,now)
            start,end,key=bounds(period,current_start-timedelta(seconds=1))
            cutover=conn.execute("SELECT value FROM economy_state WHERE key='progression_v2_rollout'").fetchone()
            if cutover and end<=datetime.fromisoformat(json.loads(cutover[0])['activated_at']):
                # Closed periods before activation have no v2 entitlement.
                return []
            prior=conn.execute('SELECT receipt_json FROM leaderboard_settlements WHERE period_type=? AND period_key=?',(period,key)).fetchone()
            if prior:return []
            legacy=conn.execute("SELECT 1 FROM sqlite_master WHERE name='weekly_reward_batches'").fetchone()
            if period=='weekly' and legacy and conn.execute('SELECT 1 FROM weekly_reward_batches WHERE period_key=?',(key,)).fetchone():
                conn.execute('INSERT INTO leaderboard_settlements VALUES(?,?,?,?)',(period,key,'[]',version));return []
            start = _unpaid_start(conn, period, start, end)
            if start >= end:
                return []
            rows=leaderboard_in(conn,start,end);awards=[]
            rule=config['leaderboard'][period]
            label = period_label(period, end)
            from systems.custom_card_notices import queue_leaderboard_in
            winners = []
            for item in rows:
                rank=item['rank'];user=item['user_id']
                if period == 'weekly':
                    from systems.achievement_challenges import record
                    record(conn, 'weekly:'+key, user, {'weekly_place': rank}, end)
                coins = rule['coins'][rank-1] if rank <= len(rule['coins']) else 0
                xp = rule['xp'][rank-1] if rank <= len(rule['xp']) else 0
                if rank <= 10:
                    winners.append({**item, 'coins': coins, 'xp': xp})
                if not (coins or xp):
                    continue
                apply_in(conn,'leaderboard:'+period+':'+key,user,'leaderboard',period+'_award',version,payload={'period':period,'period_key':key,'rank':rank},xp=xp,coins=coins)
                queue_leaderboard_in(conn, user, period, key, rank, coins, xp, label)
                awards.append((rank,user,coins))
            conn.execute('INSERT OR REPLACE INTO foundation_settings VALUES (?,?)',
                         ('leaderboard-last:'+period, json.dumps({'label':label,'winners':winners},ensure_ascii=False)))
            conn.execute('INSERT INTO leaderboard_settlements VALUES(?,?,?,?)',(period,key,json.dumps(awards),version))
            if period=='weekly':
                conn.execute('CREATE TABLE IF NOT EXISTS weekly_reward_batches(period_key TEXT PRIMARY KEY,awards_json TEXT NOT NULL,awarded_at TEXT NOT NULL)')
                conn.execute('INSERT INTO weekly_reward_batches VALUES(?,?,?)',(key,json.dumps(awards),now.isoformat()))
            return awards
