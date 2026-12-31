-- Runs from the bat and in total for each ball of the first two overs
SELECT over, ball, batter, runs_off_bat, -extras AS given_away, runs_off_bat + extras * 1.0 AS total
FROM deliveries
WHERE match_id = 1422119 AND innings = 1 AND over < 2;

-- Name each phase of the innings
SELECT DISTINCT over,
       CASE WHEN over < 6 THEN 'powerplay' WHEN over < 15 THEN 'middle' ELSE 'death' END AS phase
FROM deliveries
ORDER BY over;

-- How each match was won, in words
SELECT match_id,
       CASE
         WHEN win_by_runs IS NOT NULL THEN winner || ' won by ' || win_by_runs || ' runs'
         WHEN win_by_wickets IS NOT NULL THEN winner || ' won by ' || win_by_wickets || ' wickets'
         WHEN result = 'tie' THEN winner || ' won the super over'
         ELSE 'No result'
       END AS outcome
FROM matches;

-- Short team names from the first letters of each word
SELECT DISTINCT team1,
       upper(left(split_part(team1, ' ', 1), 1) || left(split_part(team1, ' ', 2), 1)
             || left(split_part(team1, ' ', 3), 1)) AS short
FROM matches;

-- The day of the week of each match
SELECT match_id, dayname(day) AS weekday, dayofweek(day) IN (0, 6) AS weekend
FROM matches;

-- Winning margin with 0 where there is none
SELECT match_id, coalesce(win_by_runs, 0) AS runs, coalesce(win_by_wickets, 0) AS wickets
FROM matches;

-- Division, whole division and remainder on over numbers
SELECT DISTINCT over, over / 4 AS exact, over // 4 AS whole, over % 4 AS remaining
FROM deliveries;

-- Which side of the toss won: the caller or the other team
SELECT match_id, if(toss_winner = winner, 'toss winner', 'other team') AS won
FROM matches
WHERE winner IS NOT NULL;

-- Days between each match and the end of its year
SELECT match_id, day, date_diff('day', day, CAST(year(day) || '-12-31' AS DATE)) AS days_left
FROM matches;

-- The surname and initials of everyone who played in the first match
SELECT player,
       split_part(player, ' ', 1) AS initials,
       substr(player, instr(player, ' ') + 1) AS surname,
       length(player) AS letters
FROM players
WHERE match_id = 1422119
ORDER BY player;
