# Novus Contributions — development foundation

**Do not merge or activate until the scoring/reward schedule and verified live integration have been reviewed.** This branch is separate from PBs, PvM Diary, Bingo, GEOTW and native ticketing.

## Member experience
- Silent, automated processing of trusted Dink messages from Novus #drops (1532827868155871342; guild 1532817291048124466).
- No extra messages, DMs, forms, split documentation or mandatory staff reviews.
- Future /points personal profile and /contributions monthly/lifetime standings; no new channels.
- Preserve existing tenure, PvM Diary, CA and PB leaderboard ranks. No rank/role changes or prizes from this feature.
- Initially credit only the verified recipient; group participation and split amounts cannot be inferred from a drop announcement.
- Balance consistent activity against RNG; final scores, price floors, thresholds, caps, reward purpose and any historical start date require approval. No automatic backfill.

## Staged infrastructure
- contributions_policy.py: explicit guild/channel/webhook allowlist, cutoff, normalized evidence, verified Discord/WOM identity and disabled default scoring.
- contributions_store.py: independent persistent SQLite ledger; unique event keys and atomic awards, duplicate/restart protection, monthly (Eastern time) and lifetime category totals and active-member standings.
- Tests use fictional fixture values only. No real scores are configured.
- The store has interfaces for future verified observations; it is NOT connected to a live bot listener or commands.

## Remaining integration
1. Inspect real Dink payloads (including custom message templates and embedded data), identify trusted webhook IDs and verify reliable event identifiers. Never infer item/quantity or sender from arbitrary user messages. If stable replay identity is unavailable, define conservative deduplication before awarding. Ignore ambiguous evidence quietly, with aggregate diagnostics only.
2. Verify stable RSN-to-Discord/WOM identity using existing linked-account and active membership records, including renamed accounts and alts. The supplied VerifiedIdentity object is a contract, not a live membership lookup.
3. Add the opt-in, read-only adapter to Apex, with a separate database on the persistent volume; verify required gateway intents and #drops permissions. Do not enable message-content access or change production settings in this PR. Establish restart recovery, event reconciliation and safe historical cutoff. No raw message/attachment archive needed for initial observations.
4. Add approved Wiki valuation/scoring policy, versioned awards, correction/audit workflow, and recipient-only rule. Avoid double-counting pets/cosmetics and ordinary loot events. Review season/tenure behavior for departures and rejoining.
5. Implement /points and /contributions with active member visibility, then future verified sources (WOM competition/progression, Raider attendance, Bingo). The current ledger ingestion is Dink-specific; additional source adapters require their own verified evidence and deduplication contracts.
6. Test with genuine sanitized fixtures; verify no Discord posts, DMs, role mutations, or disruption to other Apex features. Start with dry-run observations, compare against expected records, and enable scoring only after explicit approval.

No deployment or production writes are part of this branch.
