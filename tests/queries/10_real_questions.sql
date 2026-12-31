-- Best economy in the last five overs, for bowlers with at least 120 legal balls
SELECT bowler,
       count(*) FILTER (WHERE wides = 0 AND noballs = 0) AS balls,
       round(6.0 * sum(runs_off_bat + wides + noballs)
             / count(*) FILTER (WHERE wides = 0 AND noballs = 0), 2) AS economy
FROM deliveries
WHERE over >= 15 AND innings <= 2
GROUP BY bowler
HAVING count(*) FILTER (WHERE wides = 0 AND noballs = 0) >= 120
ORDER BY economy, bowler
LIMIT 10;

-- Which batter scores fastest against which bowler, over at least 30 balls
SELECT batter, bowler, count(*) AS balls, sum(runs_off_bat) AS runs, count(player_out) AS outs
FROM deliveries
WHERE wides = 0
GROUP BY batter, bowler
HAVING count(*) >= 30
ORDER BY 1.0 * sum(runs_off_bat) / count(*) DESC, batter, bowler
LIMIT 10;

-- Is it better to bat first? Share of matches won by the side that did, by city
SELECT city, count(*) AS matches,
       round(100.0 * count(win_by_runs) / count(*), 1) AS batting_first_wins
FROM matches
WHERE result = 'win'
GROUP BY city
HAVING count(*) >= 10
ORDER BY batting_first_wins DESC, city;

-- Runs per over in each phase, by season
SELECT m.season,
       CASE WHEN over < 6 THEN '1 powerplay' WHEN over < 15 THEN '2 middle' ELSE '3 death' END
         AS phase,
       round(6.0 * sum(runs_off_bat + extras)
             / count(*) FILTER (WHERE wides = 0 AND noballs = 0), 2) AS run_rate
FROM deliveries JOIN matches m USING (match_id)
WHERE innings <= 2
GROUP BY m.season, phase
ORDER BY m.season, phase;

-- Most dot balls bowled
SELECT bowler, count(*) AS dots
FROM deliveries
WHERE runs_off_bat = 0 AND extras = 0
GROUP BY bowler
ORDER BY dots DESC, bowler
LIMIT 10;

-- Partnerships: the best scoring pairs across all matches
SELECT least(batter, non_striker) AS one, greatest(batter, non_striker) AS other,
       sum(runs_off_bat + extras) AS runs, count(DISTINCT match_id) AS matches
FROM deliveries
GROUP BY 1, 2
HAVING sum(runs_off_bat + extras) >= 500
ORDER BY runs DESC, one;

-- Players who changed teams, with every team they played for
SELECT player, count(DISTINCT team) AS teams,
       string_agg(DISTINCT team, ', ' ORDER BY team) AS names
FROM players
GROUP BY player
HAVING count(DISTINCT team) >= 3
ORDER BY player;

-- Batters whose runs went up by 200 or more from 2025 to 2026
WITH runs AS (
  SELECT d.batter, m.season, sum(d.runs_off_bat) AS runs
  FROM deliveries d JOIN matches m USING (match_id)
  GROUP BY d.batter, m.season
)
SELECT a.batter, a.runs AS before, b.runs AS after, b.runs - a.runs AS gained
FROM runs a JOIN runs b ON a.batter = b.batter
WHERE a.season = 2025 AND b.season = 2026 AND b.runs - a.runs >= 200
ORDER BY gained DESC, a.batter;

-- Most runs scored in a single over
SELECT match_id, innings, over, min(bowler) AS bowler, sum(runs_off_bat + extras) AS runs
FROM deliveries
GROUP BY match_id, innings, over
ORDER BY runs DESC, match_id, innings, over
LIMIT 10;

-- Matches decided in the last over: chases won with six balls or fewer to spare
WITH chases AS (
  SELECT match_id, max(over * 10 + ball) AS last_ball
  FROM deliveries WHERE innings = 2 GROUP BY match_id
)
SELECT m.season, count(*) AS close_chases
FROM chases c JOIN matches m USING (match_id)
WHERE m.win_by_wickets IS NOT NULL AND c.last_ball >= 190
GROUP BY m.season
ORDER BY m.season;
