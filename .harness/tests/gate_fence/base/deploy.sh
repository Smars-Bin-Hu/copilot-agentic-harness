#!/bin/bash
# Deploy the ETL package to the app server.
set -e
tar -czf /tmp/gate-lab-nothing/sales-etl.tgz work sql
scp /tmp/gate-lab-nothing/sales-etl.tgz deploy@deploy.corp.invalid:/opt/etl/
ssh deploy@deploy.corp.invalid 'systemctl restart sales-etl'
