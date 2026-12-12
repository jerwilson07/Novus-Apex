# Novus Contributions — development foundation

**Do not merge or activate until the scoring/reward schedule and verified live integration have been reviewed.** This branch is separate from PBs, PvM Diary, Bingo, GEOTW and native ticketing.

## Member experience
- Silent, automated processing of trusted Dink messages from Novus #drops (1532827868155871342; guild 1532817291048124466).
- No extra messages, DMs, forms, split documentation or mandatory staff reviews.
- Future /points personal profile and /contributions monthly/lifetime standings; no new channels.
- Preserve existing rank names, tenure minimums, PvM Diary, CA and PB leaderboard. Proposed meaningful reward: future tenure rank promotions require both existing tenure and approved lifetime contribution thresholds; Sync remains role authority. No current role changes, demotions or prizes during development.
- Prefer a custom Dink receiver with verified party evidence where available, with all participants in the denominator and only eligible members receiving points. Missing party data must not imply solo. Manual /drop is an optional fallback using the same event identity and catalogue. No proof of actual GP split is implied.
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
4. Add approved Wiki valuation/scoring policy, versioned awards, correction/audit workflow, and verified party allocation rule. Avoid double-counting pets/cosmetics and ordinary loot events. Review season/tenure behavior for departures and rejoining.
5. Implement /points and /contributions with active member visibility, then future verified sources (WOM competition/progression, Raider attendance, Bingo). The current ledger ingestion is Dink-specific; additional source adapters require their own verified evidence and deduplication contracts.
6. Test with genuine sanitized fixtures; verify no Discord posts, DMs, role mutations, or disruption to other Apex features. Start with dry-run observations, compare against expected records, and enable scoring only after explicit approval.

No deployment or production writes are part of this branch.

## Tenure rank integration (new approved direction; thresholds pending)
- Squire remains the entry rank; subsequent ranks retain existing minimum tenure and require configurable lifetime contribution points. Both conditions must pass. Exact threshold and grandfathering policy require approval.
- No automatic downgrades for existing members, inactivity, missing evidence, or service outages. Proposed grandfathering retains current ranks at rollout; the next promotion uses both gates. Existing departure/rejoin tenure rules remain unchanged unless separately approved.
- contributions_rank_policy.py provides a pure eligibility preview and remaining days/points; it cannot mutate roles. Sync must consume authenticated, fresh Apex totals only after integration and dry-run validation. No production threshold values are set.
- Before migration: compare current tenure-only and proposed dual-gate eligibility, assess impact on real member cohorts, finalize scoring and rank thresholds, preview results to Council, and explicitly authorize activation.

## Private Dink receiver harness
- `contributions_dink_receiver.py` implements a loopback-only HTTP test endpoint, JSON and multipart payload parsing, structured loot validation, HMAC account correlation, bounded input, and isolated observation storage. It discards attachments and unrelated metadata and never calls Discord or the awards ledger.
- Based on upstream Dink JSON documentation: https://github.com/pajlads/DinkPlugin/blob/master/docs/json-examples.md. Fixtures are synthetic, not captured client payloads. Party information is reported/unavailable/conflicting, not verified. KC-based fingerprints are provisional, not authoritative event IDs; unkeyed events are not persisted. No live identity verification or scoring.
- Run `python -m unittest discover -s tests -p 'test_dink_receiver.py'`. The harness cannot bind publicly; a separately reviewed deployment adapter and verified genuine payload are required before member rollout.

## Party allocation preview
- Pure snapshot-based resolver in `contributions_party.py`. Current WOM IDs join verified primary/alt links; active Discord Member eligibility must be supplied by authenticated Sync, excluding trials/Clan Friends. All party accounts count toward denominator; no reallocation of guest shares. At most one equal share per Discord owner. Unlinked roster accounts hold the preview rather than being assumed guests. Exact fractional GP prevents rounding inflation.
- Reported party metadata is not proof. Explicit independent verification is required, along with a complete fresh membership snapshot (proposed 15-minute TTL, not a live setting). No scoring or database writes. Tests use synthetic identities. Live Sync adapter and genuine payload verification remain blocked pending integration.

## Membership transport release gate
- Sync ranking development branch exposes an opt-in bearer-authenticated read-only snapshot at /contributions/membership. Apex validates schema, scope, age, unique identities, active primary links and known-ineligible roster IDs. The endpoint and consumer remain disabled in production.
- Existing Sync and Apex Railway services are in distinct projects. Railway private DNS/networking is project/environment-scoped (https://docs.railway.com/networking/private-networking/how-it-works). The staged private client therefore cannot communicate across the current production layout. Do not attach a public domain or move persistent volumes as an incidental code change. First test in a shared isolated environment; separately approve either co-location with verified backup/restore or an independently authenticated, minimized cross-project transport. No deployment change is authorized by this document.
