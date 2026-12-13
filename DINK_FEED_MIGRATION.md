# Novus Dink feed migration (staged)
Independent of the ranking system; do not enable points or publish a receiver URL yet.

- Sync owns active primary/alt links and current WOM roster. Active Member or Trial Member role plus a current stable WOM-linked primary is required; Clan Friend and unlinked/departed accounts are excluded. Only current linked accounts are exported. Snapshot must be complete and no older than 60 seconds.
- Apex admission uses the current RSN and stable WOM ID from the trusted snapshot. Client-provided names, clan strings and hashes are not authentication. Add controlled account enrollment and verify origin before publication; a shared endpoint alone cannot prove identity.
- Initial supported normal-world types: Loot, Pet, Collection, Combat Achievement, Clue, Player Kill. Keep seasonal routing unchanged pending separate review. Existing personal/buddy Discord destinations stay independent.
- Next: authenticated minimal cross-project transport, bounded JSON/multipart ingress with screenshot handling, durable queue, retry deduplication, no mentions, sanitized branded messages, independent membership recheck before send. Hold on unavailable registry; never post on stale evidence. Store only necessary fields; avoid storing raw hashes or logging URLs. Test with genuine private fixtures before public rollout.
- Dink party lists for four raids only; other group boss allocation requires manual confirmation if ranking later approved.
- Rotate exposed old Novus webhook securely, test replacement with Jeremy first, migrate existing effective URLs without modifying other destinations, then retire old Novus webhook only after verified cutover. Do not publish secrets or private backups.
- No Discord sends, rank/point actions, or production runtime in this first commit.
