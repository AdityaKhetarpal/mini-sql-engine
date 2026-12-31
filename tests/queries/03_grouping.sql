-- Matches in each season
SELECT season, count(*) AS matches
FROM matches
GROUP BY season
ORDER BY season;

-- Ten highest run scorers
SELECT batter, sum(runs_off_bat) AS runs
FROM deliveries
WHERE innings <= 2
GROUP BY batter
ORDER BY runs DESC, batter
LIMIT 10;

-- Batters with at least 500 runs and a strike rate above 160
SELECT batter,
       sum(runs_off_bat) AS runs,
       round(100.0 * sum(runs_off_bat) / count(*) FILTER (WHERE wides = 0), 1) AS strike_rate
FROM deliveries
WHERE innings <= 2
GROUP BY batter
HAVING sum(runs_off_bat) >= 500
   AND 100.0 * sum(runs_off_bat) / count(*) FILTER (WHERE wides = 0) > 160
ORDER BY strike_rate DESC, batter;

-- How often each kind of dismissal happens
SELECT wicket_type, count(*) AS times
FROM deliveries
WHERE wicket_type IS NOT NULL
GROUP BY 1
ORDER BY 2 DESC, 1;

-- Sixes and fours by team
SELECT batting_team,
       count(*) FILTER (WHERE runs_off_bat = 6) AS sixes,
       count(*) FILTER (WHERE runs_off_bat = 4) AS fours
FROM deliveries
GROUP BY batting_team;

-- Average, median and spread of winning margins by city
SELECT city, count(win_by_runs) AS wins, avg(win_by_runs) AS average,
       median(win_by_runs) AS middle, stddev(win_by_runs) AS spread
FROM matches
GROUP BY city;

-- Number of different players used by each team
SELECT team, count(DISTINCT player) AS players
FROM players
GROUP BY team
ORDER BY players DESC, team;

-- One line for the whole table
SELECT count(*) AS balls, sum(runs_off_bat + extras) AS runs, count(player_out) AS wickets,
       min(match_id) AS first_match, max(match_id) AS last_match
FROM deliveries;

-- Totals of an empty group are NULL, and its count is 0
SELECT count(*) AS balls, sum(runs_off_bat) AS runs, avg(runs_off_bat) AS average
FROM deliveries
WHERE over > 50;

-- Matches in each month of each season
SELECT season, month(day) AS month, monthname(day) AS name, count(*) AS matches
FROM matches
GROUP BY season, month(day), monthname(day)
ORDER BY season, month;
