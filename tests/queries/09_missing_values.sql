-- NULL is not equal to anything, so this keeps no rows
SELECT match_id FROM matches WHERE winner = NULL;

-- <> leaves out the rows where winner is NULL
SELECT count(*) AS others FROM matches WHERE winner <> 'Mumbai Indians';

-- IS DISTINCT FROM keeps them
SELECT count(*) AS others FROM matches WHERE winner IS DISTINCT FROM 'Mumbai Indians';

-- count(*) counts rows, and count(column) skips NULLs
SELECT count(*) AS rows, count(winner) AS winners, count(DISTINCT winner) AS teams FROM matches;

-- NULLs form one group of their own
SELECT win_by_wickets, count(*) AS matches FROM matches GROUP BY win_by_wickets;

-- NULLs sort last, unless you ask for them first
SELECT match_id, win_by_runs FROM matches ORDER BY win_by_runs NULLS FIRST, match_id LIMIT 5;

-- NULLs sort last when counting down, too
SELECT win_by_runs, match_id FROM matches ORDER BY win_by_runs DESC, match_id;

-- True, false and unknown
SELECT NULL AND FALSE AS a, NULL AND TRUE AS b, NULL OR TRUE AS c, NULL OR FALSE AS d,
       NOT NULL AS e, NULL IS NULL AS f, 1 IN (2, NULL) AS g, 1 NOT IN (1, NULL) AS h;

-- NULL in a join key matches nothing, not even another NULL
SELECT count(*) AS pairs
FROM matches a JOIN matches b ON a.win_by_runs = b.win_by_runs;

-- Sums skip NULLs, but adding a NULL gives NULL
SELECT match_id, win_by_runs + win_by_wickets AS added,
       coalesce(win_by_runs, 0) + coalesce(win_by_wickets, 0) AS filled,
       greatest(win_by_runs, win_by_wickets) AS larger, nullif(win_by_wickets, 7) AS not_seven
FROM matches;
