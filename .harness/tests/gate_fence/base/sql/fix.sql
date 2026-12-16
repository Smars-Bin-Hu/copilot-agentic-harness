UPDATE dbo.orders
SET status = 'closed'
WHERE status = 'open' AND order_date < '2020-01-01';
