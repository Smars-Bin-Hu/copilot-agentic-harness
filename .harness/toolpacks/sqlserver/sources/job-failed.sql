SET NOCOUNT ON;
SELECT ISNULL((
    SELECT TOP ({limit})
           o.instance_id AS id,
           j.name AS name,
           CONVERT(varchar(19), DATETIMEFROMPARTS(o.run_date / 10000, o.run_date / 100 % 100, o.run_date % 100, o.run_time / 10000, o.run_time / 100 % 100, o.run_time % 100, 0), 126) AS at,
           ISNULL(s.step_id, 0) AS step,
           LEFT(ISNULL(s.message, o.message), 1000) AS message
    FROM msdb.dbo.sysjobhistory AS o
    JOIN msdb.dbo.sysjobs AS j ON j.job_id = o.job_id
    OUTER APPLY (
        SELECT TOP (1) h.step_id, h.message
        FROM msdb.dbo.sysjobhistory AS h
        WHERE h.job_id = o.job_id AND h.step_id > 0 AND h.run_status = 0 AND h.instance_id < o.instance_id
          AND h.instance_id > ISNULL((SELECT MAX(p.instance_id) FROM msdb.dbo.sysjobhistory AS p WHERE p.job_id = o.job_id AND p.step_id = 0 AND p.instance_id < o.instance_id), 0)
        ORDER BY h.instance_id DESC
    ) AS s
    WHERE o.step_id = 0 AND o.run_status = 0 AND j.name IN ({names})
    ORDER BY o.instance_id DESC
    FOR JSON PATH, INCLUDE_NULL_VALUES
), N'[]') AS runs
