-- Every match of the latest season, oldest first
SELECT match_id, day, team1, team2, winner
FROM matches
WHERE season = 2026
ORDER BY day, match_id;

-- Matches won by more than 80 runs
SELECT day, winner, win_by_runs
FROM matches
WHERE win_by_runs > 80
ORDER BY win_by_runs DESC, day;

-- Matches with no winner
SELECT match_id, day, team1, team2, result
FROM matches
WHERE winner IS NULL;

-- Matches in Mumbai or Chennai where the toss winner chose to bat
SELECT day, city, toss_winner
FROM matches
WHERE city IN ('Mumbai', 'Chennai') AND toss_decision = 'bat'
ORDER BY day, city;

-- Every kind of dismissal
SELECT DISTINCT wicket_type
FROM deliveries
WHERE wicket_type IS NOT NULL
ORDER BY wicket_type;

-- Venues with Stadium in the name, in any mix of capitals
SELECT DISTINCT venue
FROM matches
WHERE venue ILIKE '%stadium%' AND venue NOT LIKE '%,%';

-- Balls that gave seven or more runs in total
SELECT match_id, innings, over, ball, batter, runs_off_bat + extras AS runs
FROM deliveries
WHERE runs_off_bat + extras >= 7
ORDER BY runs DESC, match_id, innings, over, ball;

-- The 11th to the 20th closest win by runs
SELECT day, winner, win_by_runs
FROM matches
WHERE win_by_runs IS NOT NULL
ORDER BY win_by_runs, day, match_id
LIMIT 10 OFFSET 10;

-- Matches in the first week of April, in any year
SELECT day, team1, team2
FROM matches
WHERE month(day) = 4 AND day(day) BETWEEN 1 AND 7
ORDER BY day, match_id;

-- Super overs: every ball after the second innings
SELECT match_id, innings, ball, batter, bowler, runs_off_bat, player_out
FROM deliveries
WHERE NOT (innings = 1 OR innings = 2)
ORDER BY match_id, innings, over, ball;
