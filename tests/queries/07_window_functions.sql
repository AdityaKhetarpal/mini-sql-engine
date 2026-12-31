-- Top three batters in each season
SELECT season, place, batter, runs
FROM (
  SELECT m.season, d.batter, sum(d.runs_off_bat) AS runs,
         row_number() OVER (PARTITION BY m.season
                            ORDER BY sum(d.runs_off_bat) DESC, d.batter) AS place
  FROM deliveries d JOIN matches m USING (match_id)
  GROUP BY m.season, d.batter
) ranked
WHERE place <= 3
ORDER BY season, place;

-- Running total through the overs of one innings
SELECT over, sum(runs_off_bat + extras) AS runs,
       sum(sum(runs_off_bat + extras)) OVER (ORDER BY over) AS total
FROM deliveries
WHERE match_id = 1422119 AND innings = 1
GROUP BY over
ORDER BY over;

-- Rank and dense rank of winning margins, with ties
SELECT match_id, win_by_wickets,
       rank() OVER (ORDER BY win_by_wickets DESC) AS place,
       dense_rank() OVER (ORDER BY win_by_wickets DESC) AS level
FROM matches
WHERE win_by_wickets IS NOT NULL;

-- Days of rest before each match of one team
SELECT day, day - lag(day) OVER (ORDER BY day) AS days_since_last
FROM matches
WHERE 'Mumbai Indians' IN (team1, team2)
ORDER BY day;

-- Average of the last five match totals at each city
SELECT m.city, m.match_id, sum(d.runs_off_bat + d.extras) AS runs,
       avg(sum(d.runs_off_bat + d.extras)) OVER (
         PARTITION BY m.city ORDER BY m.match_id ROWS BETWEEN 4 PRECEDING AND CURRENT ROW
       ) AS last_five
FROM deliveries d JOIN matches m USING (match_id)
GROUP BY m.city, m.match_id;

-- First and last winner of each season
SELECT DISTINCT season,
       first_value(winner) OVER (PARTITION BY season ORDER BY day, match_id) AS opening_match,
       last_value(winner) OVER (PARTITION BY season ORDER BY day, match_id
                                ROWS BETWEEN UNBOUNDED PRECEDING AND UNBOUNDED FOLLOWING) AS final_match
FROM (SELECT * FROM matches WHERE winner IS NOT NULL) m;

-- Each batter's share of the runs of their team
SELECT batting_team, batter, sum(runs_off_bat) AS runs,
       100.0 * sum(runs_off_bat) / sum(sum(runs_off_bat)) OVER (PARTITION BY batting_team) AS share
FROM deliveries
GROUP BY batting_team, batter
HAVING sum(runs_off_bat) > 400;

-- Keep only the best innings of each batter, with QUALIFY
SELECT batter, match_id, sum(runs_off_bat) AS runs
FROM deliveries
WHERE innings <= 2
GROUP BY batter, match_id
QUALIFY row_number() OVER (PARTITION BY batter ORDER BY sum(runs_off_bat) DESC, match_id) = 1
    AND sum(runs_off_bat) >= 75
ORDER BY runs DESC, batter;

-- Split the bowlers into four groups by balls bowled
SELECT bowler, count(*) AS balls, ntile(4) OVER (ORDER BY count(*) DESC, bowler) AS quarter
FROM deliveries
GROUP BY bowler;

-- Longest run of wins for each team
WITH played AS (
  SELECT p.team, m.day, m.match_id, m.winner = p.team AS won
  FROM (SELECT DISTINCT match_id, team FROM players) p JOIN matches m USING (match_id)
  WHERE m.winner IS NOT NULL
), numbered AS (
  SELECT team, won,
         row_number() OVER (PARTITION BY team ORDER BY day, match_id)
           - row_number() OVER (PARTITION BY team, won ORDER BY day, match_id) AS streak
  FROM played
), streaks AS (
  SELECT team, streak, count(*) AS wins FROM numbered WHERE won GROUP BY team, streak
)
SELECT team, max(wins) AS longest FROM streaks GROUP BY team ORDER BY longest DESC, team;
