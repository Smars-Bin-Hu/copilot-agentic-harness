SELECT status, COUNT(*) AS n
FROM dbo.orders
GROUP BY status;
