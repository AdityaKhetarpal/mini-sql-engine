-- Every team name in either column
SELECT team1 AS team FROM matches
UNION
SELECT team2 FROM matches
ORDER BY team;

-- Everyone who batted or bowled in the first match, counted twice if they did both
SELECT batter AS player FROM deliveries WHERE match_id = 1422119
UNION ALL
SELECT DISTINCT bowler FROM deliveries WHERE match_id = 1422119;

-- Players who have both hit a six and taken a wicket
SELECT batter FROM deliveries WHERE runs_off_bat = 6
INTERSECT
SELECT bowler FROM deliveries WHERE wicket_type IN ('bowled', 'caught', 'lbw')
ORDER BY 1;

-- Players in a squad who never bowled
SELECT player FROM players
EXCEPT
SELECT bowler FROM deliveries;

-- EXCEPT ALL counts copies: toss wins left over after taking away match wins
SELECT toss_winner AS team FROM matches
EXCEPT ALL
SELECT winner FROM matches;

-- INTERSECT ALL keeps as many copies as both sides have
SELECT over, runs_off_bat FROM deliveries WHERE match_id = 1422119
INTERSECT ALL
SELECT over, runs_off_bat FROM deliveries WHERE match_id = 1422120;

-- INTERSECT goes before UNION
SELECT 'a' AS letter UNION SELECT 'b' INTERSECT SELECT 'c'
ORDER BY letter;

-- Brackets change that
(SELECT 'a' AS letter UNION SELECT 'b') INTERSECT SELECT 'b';

-- Whole numbers and decimals in one column
SELECT win_by_runs AS value FROM matches WHERE season = 2024
UNION
SELECT win_by_wickets / 2 FROM matches WHERE season = 2024;

-- The three best batters and the three best bowlers in one list
(SELECT 'bat' AS kind, batter AS player, sum(runs_off_bat) AS number
 FROM deliveries GROUP BY batter ORDER BY number DESC LIMIT 3)
UNION ALL
(SELECT 'bowl', bowler, count(*) FROM deliveries
 WHERE wicket_type IN ('caught', 'bowled', 'lbw', 'stumped', 'caught and bowled', 'hit wicket')
 GROUP BY bowler ORDER BY count(*) DESC, bowler LIMIT 3)
ORDER BY kind, number DESC, player;
