# Reporting on Jimmy's data

Jimmy's Postgres database holds a current copy of Kintone plus the full history. You can query it directly, so reports don't have to go through Kintone's API.

| Table | What it holds | Updated |
|---|---|---|
| cars_current | One row per car: stock, VIN, status, location, target sale Friday, recon totals. `in_open_list` turns false when a car is sold or leaves Kintone's open list. | Every hourly run, only rows that changed |
| steps_current | One row per recon step: type, vendor, drop-off, due, original due, completed, estimate status, approved amount, photos, ready-to-pay date | Every hourly run |
| people_current | Vendors and team from the Jimmy Lists sheet | Every hourly run |
| events | Every change, message, approval, page tap and location move, with a time stamp. Append-only, so nothing can be edited or deleted. | As it happens |
| messages | Every text and email, both incoming and outgoing | As it happens |
| estimates | Every estimate, second quote and supplement, with the decision and who made it | As it happens |
| photos, transport_jobs | Before and after photos, and driver moves | As it happens |

## Connect Metabase or Looker Studio

1. In Render, open the Postgres database and turn on external access for the reporting tool's IP addresses only.
2. Connect as the Render admin user with `psql`, then create a read-only login (pick your own password):

```sql
CREATE ROLE reports LOGIN PASSWORD 'choose-a-long-password';
GRANT CONNECT ON DATABASE jimmy TO reports;
GRANT USAGE ON SCHEMA public TO reports;
GRANT SELECT ON ALL TABLES IN SCHEMA public TO reports;
ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT SELECT ON TABLES TO reports;
```

3. In Metabase or Looker Studio, add a PostgreSQL source with Render's external host, database `jimmy`, user `reports`, and SSL turned on.

## Backups

The hourly copy lives in the same database as everything else, so if that database is lost, the copy goes with it. The nightly backup job writes a compressed file of everything to Backblaze B2, a separate company, where it can't be deleted for 90 days. Keep both.

## Example: days from purchase to ready, by month

```sql
SELECT date_trunc('month', c.purchase_date) AS month,
       avg(c.est_ready_date - c.purchase_date) AS avg_days_to_ready,
       count(*) AS cars
FROM cars_current c
WHERE c.purchase_date IS NOT NULL
GROUP BY 1 ORDER BY 1;
```
