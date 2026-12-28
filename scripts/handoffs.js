// Run in mongosh against the selected database. Synthetic examples use a separate DB.
db.handoff_events.find(
  {resolution_status: {$in: ['pending', 'resolved']}},
  {_id: 0, visit_id: 1, workflow_run_id: 1, reason: 1, priority: 1, resolution_status: 1}
).sort({created_at: -1}).forEach(doc => printjson(doc));
