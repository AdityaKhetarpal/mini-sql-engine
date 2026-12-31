-- Innings totals of 250 or more
WITH totals AS (
  SELECT match_id, innings, batting_team, sum(runs_off_bat + extras) AS runs
  FROM deliveries
  GROUP BY match_id, innings, batting_team
)
SELECT m.day, t.batting_team, t.runs
FROM totals t
JOIN matches m USING (match_id)
WHERE t.runs >= 250
ORDER BY t.runs DESC, m.day, t.batting_team;

-- Check the source: does the team with more runs match the winner by runs?
WITH totals AS (
  SELECT match_id,
         sum(runs_off_bat + extras) FILTER (WHERE innings = 1) AS first,
         sum(runs_off_bat + extras) FILTER (WHERE innings = 2) AS second
  FROM deliveries GROUP BY match_id
)
SELECT count(*) AS checked, count(*) FILTER (WHERE first - second = win_by_runs) AS agree
FROM totals JOIN matches USING (match_id)
WHERE win_by_runs IS NOT NULL;

-- Points table for the latest season
WITH played AS (
  SELECT team1 AS team, winner, result FROM matches WHERE season = 2026 AND match_number IS NOT NULL
  UNION ALL
  SELECT team2, winner, result FROM matches WHERE season = 2026 AND match_number IS NOT NULL
)
SELECT team, count(*) AS played, count(*) FILTER (WHERE winner = team) AS won,
       sum(CASE WHEN winner = team THEN 2 WHEN result = 'no result' THEN 1 ELSE 0 END) AS points
FROM played
GROUP BY team
ORDER BY points DESC, team;

-- Century makers
WITH scores AS (
  SELECT match_id, batter, sum(runs_off_bat) AS runs FROM deliveries
  WHERE innings <= 2 GROUP BY match_id, batter
), hundreds AS (
  SELECT * FROM scores WHERE runs >= 100
)
SELECT batter, count(*) AS hundreds, max(runs) AS best
FROM hundreds
GROUP BY batter
ORDER BY hundreds DESC, best DESC, batter;

-- Win share when batting first and when chasing
WITH decided AS (
  SELECT win_by_runs IS NOT NULL AS defended FROM matches WHERE result = 'win'
)
SELECT defended, count(*) AS wins,
       round(100.0 * count(*) / (SELECT count(*) FROM decided), 2) AS share
FROM decided
GROUP BY defended;

-- Best bowling figures in one match
WITH figures AS (
  SELECT match_id, bowler,
         count(*) FILTER (WHERE wicket_type IN ('caught', 'bowled', 'lbw', 'stumped',
                                                'caught and bowled', 'hit wicket')) AS wickets,
         sum(runs_off_bat + wides + noballs) AS runs
  FROM deliveries GROUP BY match_id, bowler
)
SELECT bowler, wickets, runs, match_id
FROM figures
WHERE wickets >= 4
ORDER BY wickets DESC, runs, bowler, match_id;

-- The same step used twice: teams that beat their own average total
WITH totals AS (
  SELECT match_id, batting_team, sum(runs_off_bat + extras) AS runs
  FROM deliveries WHERE innings <= 2 GROUP BY match_id, batting_team
), averages AS (
  SELECT batting_team, avg(runs) AS average FROM totals GROUP BY batting_team
)
SELECT t.batting_team, count(*) AS above
FROM totals t JOIN averages a USING (batting_team)
WHERE t.runs > a.average
GROUP BY t.batting_team;

-- Columns of a step can be renamed
WITH sixes (team, hits) AS (
  SELECT batting_team, count(*) FROM deliveries WHERE runs_off_bat = 6 GROUP BY batting_team
)
SELECT team, hits FROM sixes WHERE hits > (SELECT avg(hits) FROM sixes) ORDER BY hits DESC;

-- Toss: how often does winning it lead to winning the match, by season
WITH t AS (
  SELECT season, (toss_winner = winner) AS won_both FROM matches WHERE winner IS NOT NULL
)
SELECT season, count(*) AS matches, avg(CASE WHEN won_both THEN 1.0 ELSE 0.0 END) AS share
FROM t GROUP BY season ORDER BY season;

-- A step inside a step
WITH outer_step AS (
  WITH inner_step AS (SELECT over, sum(runs_off_bat) AS runs FROM deliveries GROUP BY over)
  SELECT over, runs FROM inner_step WHERE runs > 4000
)
SELECT count(*) AS overs, sum(runs) AS runs FROM outer_step;
