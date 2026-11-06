-- Has a different or reset phone been syncing into an existing device row?
-- (Calls are unique on (device_id, client_call_id); while device rows were
-- reused across phones, a new phone's calls could collide with the old one's
-- and be dropped, or get the old call's recording request.)
--
-- Read-only: everything runs in a READ ONLY transaction that is rolled back.
--   psql "$DATABASE_URL" -f scripts/sql/s2_detect.sql
BEGIN READ ONLY;

-- 0. Users with more than one device row. Before 0002_one_active_device_per_user
--    this should be empty; after it, old phones keep their (deactivated) rows.
SELECT user_id, count(*) AS device_rows
FROM devices GROUP BY user_id HAVING count(*) > 1;

-- 1. Devices whose call-log IDs went backwards. A phone's CallLog _ID only
--    grows, so a call stored after a much higher ID means a different or
--    reset phone has been syncing into this device row.
WITH c AS (
  SELECT device_id, created_at, client_call_id::bigint AS cid
  FROM calls WHERE client_call_id ~ '^[0-9]{1,18}$'
), w AS (
  SELECT c.*, max(cid) OVER (PARTITION BY device_id ORDER BY created_at, cid
                             ROWS BETWEEN UNBOUNDED PRECEDING AND 1 PRECEDING) AS prev_max
  FROM c
)
SELECT u.name AS agent, d.id AS device_id, d.brand, d.model,
       count(*) FILTER (WHERE w.cid < w.prev_max)        AS calls_after_id_drop,
       min(w.created_at) FILTER (WHERE w.cid < w.prev_max) AS first_drop_at,
       max(w.prev_max - w.cid)                           AS biggest_drop,
       count(*)                                      AS calls_on_device
FROM w JOIN devices d ON d.id = w.device_id JOIN users u ON u.id = d.user_id
GROUP BY u.name, d.id, d.brand, d.model
HAVING count(*) FILTER (WHERE w.cid < w.prev_max) > 0
ORDER BY first_drop_at;

-- 2. Estimated dropped calls per affected device: IDs the new phone has
--    reached that were already taken by the old phone's stored calls. Each
--    such ID the new phone used was silently dropped by uq_device_call.
WITH c AS (
  SELECT device_id, created_at, client_call_id::bigint AS cid
  FROM calls WHERE client_call_id ~ '^[0-9]{1,18}$'
), w AS (
  SELECT c.*, max(cid) OVER (PARTITION BY device_id ORDER BY created_at, cid
                             ROWS BETWEEN UNBOUNDED PRECEDING AND 1 PRECEDING) AS prev_max
  FROM c
), switch AS (
  SELECT device_id, min(created_at) AS t FROM w WHERE cid < prev_max GROUP BY device_id
), new_phone AS (
  SELECT c.device_id, min(c.cid) AS lo, max(c.cid) AS hi, count(*) AS stored_since_switch
  FROM c JOIN switch s ON s.device_id = c.device_id AND c.created_at >= s.t
  GROUP BY c.device_id
)
SELECT n.device_id, s.t AS switched_around, n.lo, n.hi, n.stored_since_switch,
       (SELECT count(*) FROM c WHERE c.device_id = n.device_id
          AND c.created_at < s.t AND c.cid BETWEEN n.lo AND n.hi) AS est_dropped_calls
FROM new_phone n JOIN switch s USING (device_id)
ORDER BY est_dropped_calls DESC;

-- 3. Recordings probably attached to the wrong call: an old-phone call whose
--    first recording arrived after the new phone took over the row (the new
--    phone's colliding call asked for "its" recording via need_recording).
WITH c AS (
  SELECT device_id, created_at, client_call_id::bigint AS cid
  FROM calls WHERE client_call_id ~ '^[0-9]{1,18}$'
), w AS (
  SELECT c.*, max(cid) OVER (PARTITION BY device_id ORDER BY created_at, cid
                             ROWS BETWEEN UNBOUNDED PRECEDING AND 1 PRECEDING) AS prev_max
  FROM c
), switch AS (
  SELECT device_id, min(created_at) AS t FROM w WHERE cid < prev_max GROUP BY device_id
)
SELECT u.name AS agent, k.id AS call_id, k.client_call_id, k.phone_number,
       k.started_at, r.uploaded_at, r.uploaded_at - k.started_at AS upload_delay
FROM recordings r
JOIN calls k ON k.id = r.call_id
JOIN switch s ON s.device_id = k.device_id
JOIN users u ON u.id = k.user_id
WHERE k.created_at < s.t AND r.uploaded_at >= s.t
ORDER BY u.name, k.started_at;

-- 4. Weak signal: phone heartbeats today but nothing new stored for 3+ days
--    (every new call colliding). Also matches an agent who just isn't calling.
SELECT u.name AS agent, d.last_synced_at AS last_heartbeat, max(k.created_at) AS newest_call_stored
FROM devices d
JOIN users u ON u.id = d.user_id
LEFT JOIN calls k ON k.device_id = d.id
WHERE u.role = 'agent' AND u.is_active
GROUP BY u.name, d.id, d.last_synced_at
HAVING d.last_synced_at > now() - interval '1 day'
   AND coalesce(max(k.created_at), 'epoch') < now() - interval '3 days'
ORDER BY u.name;

ROLLBACK;
