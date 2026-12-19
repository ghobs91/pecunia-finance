-- Canonical, order-independent fingerprint of every user table.
--
-- Used by scripts/verify-backup.sh to prove that a restored database is
-- byte-for-byte equivalent in content to the live one. `md5(row::text)`
-- sorted before aggregation makes the result independent of physical row
-- order, so a restored table with identical rows always has the same
-- signature.
--
-- Output (one line per table, psql -A -t):  schema.table<TAB>rows<TAB>signature
\pset footer off
SET work_mem = '256MB';

SELECT format(
  'SELECT %L AS tbl, count(*) AS n, md5(coalesce(string_agg(md5(x::text), '''' ORDER BY md5(x::text)), '''')) AS sig FROM %I.%I x',
  schemaname || '.' || relname, schemaname, relname
)
FROM pg_stat_user_tables
ORDER BY 1
\gexec
