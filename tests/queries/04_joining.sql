-- Runs off the bat in each season
SELECT m.season, sum(d.runs_off_bat) AS runs
FROM deliveries d
JOIN matches m ON d.match_id = m.match_id
GROUP BY m.season
ORDER BY m.season;

-- Top scorer at each city
SELECT city, arg_max(batter, runs) AS batter, max(runs) AS runs
FROM (SELECT m.city, d.batter, sum(d.runs_off_bat) AS runs
      FROM deliveries d JOIN matches m USING (match_id)
      GROUP BY m.city, d.batter) totals
WHERE runs > 250
GROUP BY city
ORDER BY city;

-- Players of the match and the team they played for
SELECT m.day, m.player_of_match, p.team
FROM matches m
LEFT JOIN players p ON p.match_id = m.match_id AND p.player = m.player_of_match
ORDER BY m.day, m.match_id;

-- Players who were in the side but never faced a ball in that match
SELECT p.match_id, p.player
FROM players p
LEFT JOIN deliveries d ON d.match_id = p.match_id AND d.batter = p.player
WHERE d.match_id IS NULL AND p.team = 'Gujarat Titans';

-- Pairs of matches played on the same day
SELECT a.day, a.match_id AS first_match, b.match_id AS second_match
FROM matches a
JOIN matches b ON a.day = b.day AND a.match_id < b.match_id
ORDER BY a.day, a.match_id, b.match_id;

-- Every pair of teams, and how often they have met
WITH teams AS (SELECT DISTINCT team1 AS team FROM matches UNION SELECT team2 FROM matches)
SELECT a.team, b.team AS other, count(m.match_id) AS meetings
FROM teams a
CROSS JOIN teams b
LEFT JOIN matches m ON (m.team1 = a.team AND m.team2 = b.team)
                    OR (m.team1 = b.team AND m.team2 = a.team)
WHERE a.team < b.team
GROUP BY a.team, b.team;

-- Batters and bowlers with the same name: people who did both
SELECT player, runs, wickets
FROM (SELECT batter AS player, sum(runs_off_bat) AS runs FROM deliveries GROUP BY batter) bat
JOIN (SELECT bowler AS player, count(wicket_type) AS wickets FROM deliveries GROUP BY bowler) bowl
  USING (player)
WHERE runs > 200 AND wickets > 10
ORDER BY player;

-- A full join: runs in 2025 beside runs in 2026, even for people who played only one
SELECT player, a.runs AS runs_2025, b.runs AS runs_2026
FROM (SELECT batter AS player, sum(runs_off_bat) AS runs
      FROM deliveries JOIN matches USING (match_id) WHERE season = 2025 GROUP BY batter) a
FULL JOIN (SELECT batter AS player, sum(runs_off_bat) AS runs
      FROM deliveries JOIN matches USING (match_id) WHERE season = 2026 GROUP BY batter) b
  USING (player);

-- Every city beside every season, with the matches played there
SELECT c.city, s.season, count(m.match_id) AS matches
FROM (SELECT DISTINCT city FROM matches) c
CROSS JOIN (SELECT DISTINCT season FROM matches) s
LEFT JOIN matches m ON m.city = c.city AND m.season = s.season
GROUP BY c.city, s.season;

-- A right join keeps matches where nobody hit a six
SELECT m.match_id, count(d.batter) AS sixes
FROM (SELECT match_id, batter FROM deliveries WHERE runs_off_bat = 6) d
RIGHT JOIN matches m ON d.match_id = m.match_id
GROUP BY m.match_id
ORDER BY sixes, m.match_id;
