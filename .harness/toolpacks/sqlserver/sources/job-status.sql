SET NOCOUNT ON;
DECLARE @since datetime = DATEADD(minute, -{minutes}, GETDATE());
WITH runs AS (
    SELECT h.job_id, h.instance_id, h.run_status, h.message, t.at,
           h.run_duration / 10000 * 3600 + h.run_duration / 100 % 100 * 60 + h.run_duration % 100 AS seconds,
           ROW_NUMBER() OVER (PARTITION BY h.job_id ORDER BY h.instance_id DESC) AS newest
    FROM msdb.dbo.sysjobhistory AS h
    CROSS APPLY (SELECT DATETIMEFROMPARTS(h.run_date / 10000, h.run_date / 100 % 100, h.run_date % 100, h.run_time / 10000, h.run_time / 100 % 100, h.run_time % 100, 0) AS at) AS t
    WHERE h.step_id = 0 AND h.run_date >= CONVERT(int, CONVERT(char(8), DATEADD(day, -1, @since), 112))
      AND DATEADD(second, h.run_duration / 10000 * 3600 + h.run_duration / 100 % 100 * 60 + h.run_duration % 100, t.at) >= @since
), past AS (
    SELECT h.job_id, DATETIMEFROMPARTS(h.run_date / 10000, h.run_date / 100 % 100, h.run_date % 100, h.run_time / 10000, h.run_time / 100 % 100, h.run_time % 100, 0) AS at
    FROM msdb.dbo.sysjobhistory AS h
    WHERE h.step_id = 0 AND h.run_date BETWEEN CONVERT(int, CONVERT(char(8), DATEADD(day, -8, @since), 112)) AND CONVERT(int, CONVERT(char(8), GETDATE(), 112))
), habit AS (
    SELECT job_id, MAX(CASE WHEN at <= DATEADD(day, -7, GETDATE()) THEN 1 ELSE 0 END) AS reaches,
           MAX(CASE WHEN at BETWEEN DATEADD(day, -7, @since) AND DATEADD(day, -7, GETDATE()) THEN 1 ELSE 0 END) AS week,
           MAX(CASE WHEN at BETWEEN DATEADD(day, -1, @since) AND DATEADD(day, -1, GETDATE()) THEN 1 ELSE 0 END) AS day
    FROM past GROUP BY job_id
), totals AS (
    SELECT job_id, COUNT(*) AS runs, SUM(CASE WHEN run_status = 0 THEN 1 ELSE 0 END) AS failed, NULLIF(MAX(CASE WHEN run_status = 0 THEN instance_id ELSE 0 END), 0) AS failed_id
    FROM runs GROUP BY job_id
)
SELECT ISNULL((
    SELECT TOP ({limit})
           j.name AS name,
           CASE WHEN a.start_execution_date IS NOT NULL THEN 'running' WHEN r.run_status = 1 THEN 'succeeded' WHEN r.run_status = 0 THEN 'failed' WHEN r.run_status = 3 THEN 'canceled'
                WHEN r.job_id IS NULL THEN 'not_run' ELSE 'unknown' END AS result,
           CONVERT(varchar(19), ISNULL(a.start_execution_date, r.at), 126) AS at,
           CASE WHEN a.start_execution_date IS NOT NULL THEN DATEDIFF(second, a.start_execution_date, GETDATE()) ELSE r.seconds END AS seconds,
           ISNULL(t.runs, 0) AS runs,
           ISNULL(t.failed, 0) AS failed,
           t.failed_id AS failed_id,
           ISNULL(s.step_id, 0) AS step,
           LEFT(ISNULL(s.message, f.message), 1000) AS message,
           CAST(j.enabled AS int) AS enabled,
           u.seconds AS usual,
           DATEDIFF(second, ISNULL(a.start_execution_date, r.at), GETDATE()) AS ago,
           DATEDIFF(second, GETDATE(), n.next_scheduled_run_date) AS due_in,
           CASE WHEN b.reaches = 1 THEN b.week ELSE ISNULL(b.day, 0) END AS expected
    FROM msdb.dbo.sysjobs AS j
    LEFT JOIN runs AS r ON r.job_id = j.job_id AND r.newest = 1
    LEFT JOIN totals AS t ON t.job_id = j.job_id
    LEFT JOIN runs AS f ON f.job_id = j.job_id AND f.instance_id = t.failed_id
    OUTER APPLY (
        SELECT TOP (1) v.start_execution_date
        FROM msdb.dbo.sysjobactivity AS v
        WHERE v.job_id = j.job_id AND v.session_id = (SELECT MAX(x.session_id) FROM msdb.dbo.sysjobactivity AS x) AND v.start_execution_date IS NOT NULL AND v.stop_execution_date IS NULL
    ) AS a
    OUTER APPLY (
        SELECT TOP (1) h.step_id, h.message
        FROM msdb.dbo.sysjobhistory AS h
        WHERE h.job_id = j.job_id AND h.step_id > 0 AND h.run_status = 0 AND h.instance_id < t.failed_id
          AND h.instance_id > ISNULL((SELECT MAX(p.instance_id) FROM msdb.dbo.sysjobhistory AS p WHERE p.job_id = j.job_id AND p.step_id = 0 AND p.instance_id < t.failed_id), 0)
        ORDER BY h.instance_id DESC
    ) AS s
    LEFT JOIN habit AS b ON b.job_id = j.job_id
    OUTER APPLY (
        SELECT AVG(g.seconds) AS seconds
        FROM (SELECT TOP (10) h.run_duration / 10000 * 3600 + h.run_duration / 100 % 100 * 60 + h.run_duration % 100 AS seconds
              FROM msdb.dbo.sysjobhistory AS h WHERE h.job_id = j.job_id AND h.step_id = 0 AND h.run_status = 1 ORDER BY h.instance_id DESC) AS g
    ) AS u
    OUTER APPLY (
        SELECT TOP (1) v.next_scheduled_run_date
        FROM msdb.dbo.sysjobactivity AS v
        WHERE v.job_id = j.job_id AND v.session_id = (SELECT MAX(x.session_id) FROM msdb.dbo.sysjobactivity AS x) AND v.next_scheduled_run_date > GETDATE()
    ) AS n
    WHERE j.name IN ({names})
    ORDER BY j.name
    FOR JSON PATH, INCLUDE_NULL_VALUES
), N'[]') AS jobs
