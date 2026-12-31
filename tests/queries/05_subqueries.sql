-- Matches with the largest win of all
SELECT day, winner, win_by_runs
FROM matches
WHERE win_by_runs = (SELECT max(win_by_runs) FROM matches);

-- The largest win by runs in each season
SELECT season, day, winner, win_by_runs
FROM matches m
WHERE win_by_runs = (SELECT max(win_by_runs) FROM matches x WHERE x.season = m.season)
ORDER BY season, day;

-- Bowlers who dismissed Virat Kohli
SELECT DISTINCT bowler
FROM deliveries
WHERE player_out = 'V Kohli' AND wicket_type NOT IN ('run out', 'retired hurt')
ORDER BY bowler;

-- Players of the match who also bowled in that match
SELECT match_id, player_of_match
FROM matches m
WHERE EXISTS (SELECT 1 FROM deliveries d
              WHERE d.match_id = m.match_id AND d.bowler = m.player_of_match);

-- People who bowled but were never out
SELECT DISTINCT bowler
FROM deliveries
WHERE bowler NOT IN (SELECT player_out FROM deliveries WHERE player_out IS NOT NULL);

-- NOT IN with a NULL in the list keeps nothing
SELECT count(*) AS bowlers
FROM deliveries
WHERE bowler NOT IN (SELECT player_out FROM deliveries);

-- Each match beside the average margin of its season
SELECT match_id, win_by_runs,
       (SELECT avg(win_by_runs) FROM matches x WHERE x.season = m.season) AS season_average
FROM matches m
WHERE win_by_runs IS NOT NULL;

-- Teams that have won at every city where they have played at least five times
SELECT team
FROM (SELECT DISTINCT team1 AS team FROM matches) t
WHERE NOT EXISTS (
  SELECT city FROM matches m
  WHERE t.team IN (m.team1, m.team2)
  GROUP BY city
  HAVING count(*) >= 5 AND count(*) FILTER (WHERE winner = t.team) = 0
);

-- Batters who scored more than twice the average of all batters
SELECT batter, runs
FROM (SELECT batter, sum(runs_off_bat) AS runs FROM deliveries GROUP BY batter) t
WHERE runs > 2 * (SELECT avg(runs)
                  FROM (SELECT sum(runs_off_bat) AS runs FROM deliveries GROUP BY batter) x)
ORDER BY runs DESC, batter;

-- The last match of each team
SELECT t.team, (SELECT max(day) FROM matches m WHERE m.team1 = t.team OR m.team2 = t.team) AS last
FROM (SELECT DISTINCT team FROM players) t
ORDER BY t.team;
