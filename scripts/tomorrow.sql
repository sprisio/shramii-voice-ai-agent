SELECT t.id AS technician, t.name AS technician_name,
       c.id AS customer, c.name AS customer_name, v.appliance,
       v.visit_date, w.label AS time_window, v.status AS booking_status,
       a.source, v.priority, v.status = 'review' AS manual_review,
       (v.status = 'confirmed' AND v.priority = 'normal' AND t.active) AS sql_ready
FROM assignments a
JOIN technicians t ON t.id = a.technician_id
JOIN visits v ON v.id = a.visit_id
JOIN customers c ON c.id = v.customer_id
JOIN schedule_slots w ON w.id = a.slot_id
WHERE a.status = 'active'
  AND a.business_date = (CURRENT_TIMESTAMP AT TIME ZONE 'Asia/Kolkata')::date + 1
ORDER BY t.id, w.starts;
