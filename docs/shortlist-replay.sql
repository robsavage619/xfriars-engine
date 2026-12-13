-- Exploratory winter replay. Rank without future data. Score only after picking.
-- Use the laptop padres.db snapshot, statcast_batting_expected only.
-- No inference about player availability, cost, health or team fit.
WITH pool AS (
    SELECT year, player_id, pa, woba, est_woba,
           sum(pa * woba) OVER w / sum(pa) OVER w AS lg,
           sum(pa * est_woba) OVER w / sum(pa) OVER w AS xlg
    FROM statcast_batting_expected
    WHERE year BETWEEN 2015 AND 2025 AND pa >= 50
    WINDOW w AS (PARTITION BY year)
), eligible AS (
    SELECT *, (pa*woba + 220*lg)/(pa+220) AS actual,
           (pa*est_woba + 220*xlg)/(pa+220) AS expected
    FROM pool
    WHERE year NOT IN (2019,2020,2025) AND pa>=300 AND woba<lg
), history AS (
    SELECT e.year, e.player_id,
        sum((3-e.year+h.year)*h.pa*(h.woba-h.lg))/(220*3+sum((3-e.year+h.year)*h.pa)) AS track
    FROM eligible e JOIN pool h ON e.player_id=h.player_id AND h.year BETWEEN e.year-2 AND e.year
    GROUP BY e.year, e.player_id
), ranked AS (
    SELECT *, row_number() OVER (PARTITION BY year ORDER BY track DESC, player_id) AS m,
              row_number() OVER (PARTITION BY year ORDER BY pa DESC, player_id) AS volume,
              row_number() OVER (PARTITION BY year ORDER BY actual DESC, player_id) AS a,
              row_number() OVER (PARTITION BY year ORDER BY expected DESC, player_id) AS x
    FROM eligible JOIN history USING(year,player_id)
), picks AS (
    SELECT r.*, k FROM ranked r CROSS JOIN (VALUES (5),(10),(20)) t(k)
    WHERE least(a,x,m,volume)<=k
), scored AS (
    SELECT p.*, coalesce(f.pa>=300 AND f.woba>f.lg,false) AS hit,
           coalesce(f.pa>=300,false) AS regular
    FROM picks p LEFT JOIN pool f ON f.player_id=p.player_id AND f.year=p.year+1
)
SELECT k,year,count(*) FILTER (a<=k) AS slots, count(*) FILTER(a<=k AND x<=k) AS shared,
       count(*) FILTER(a<=k AND hit) AS actual_hits,count(*) FILTER(x<=k AND hit) AS expected_hits,
       count(*) FILTER(a<=k AND regular) AS actual_regular,count(*) FILTER(x<=k AND regular) AS expected_regular,
       count(*) FILTER(m<=k AND hit) AS history_hits, count(*) FILTER(volume<=k AND hit) AS volume_hits
FROM scored GROUP BY GROUPING SETS ((k,year),(k)) ORDER BY k,year;
