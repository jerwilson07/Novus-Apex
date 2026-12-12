# Bingo registration-only operation

The Discord gameplay implementation is retired at Jeremy's request. Historical source remains in Git at 58efcc18059a86e7bc29fdd4e94d3244b5861cbd; registration records, milestone receipts, private planning channel, historical messages and SQLite tables are not deleted. Do not repurpose these records as a live board.

Apex still imports signups and sends the existing private planning milestone dashboard every ten unique eligible registrations (next unreported threshold, starting at 40). Retain existing filtering and recovery logic, and the destination privacy checks. No gameplay commands, Onyx views, demo chat, skill reports, scoring, or category provisioning/deletion are started. Website replacement is a future project, not enabled.

Verify CI, Railway deployment, and startup logs for registration-only mode, successful registration sync and milestone reporting. A real new milestone is not required to verify startup; do not manufacture signups.
