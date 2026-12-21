# Novus Contributions — development foundation

**Do not merge or activate until the scoring/reward schedule and verified live integration have been reviewed.** This branch is separate from PBs, PvM Diary, Bingo, GEOTW and native ticketing.

## Current release checkpoint (December 21, 2026 ET)

**Release candidate is not authorized for live awards, promotion or migration.** This section supersedes the older checkpoint and historical notes below. The candidate is `integration/ranking-prelaunch-dec20`; the Council portal's structured rank and reward data on main and its ranking branch matched at this review. Use the current candidate `contributions_ranking_draft.json` for values. Use `CP_MIGRATION_REVIEW.md` for the separate private authorization and execution sequence.

### Verified live readback (11:12 AM ET, before the latest Clan Friend change)

- Apex main `bf73e4f20c62fa6bcf5d054e1157fcd778540417` deployed SUCCESS. Member-facing rank/achievement panels no longer have redundant footers; release integration includes the same cleanup.
- Authenticated cohort 200 and unauthenticated 404. 115 full members compared, five linked trials, no missing rank or tenure among the evaluated full members; two full-member primary holds (one missing, one invalid), four verified trial windows and one unverified start. This is a rank/tenure-only observation, not a post-migration placement distribution.
- All nine tenure/prestige roles and the bot's hierarchy were verified, no privileged rank roles, zero role or CP writes. Reviewed CP ledger schema was readable with zero reviewed point rows. Empty ledger does not establish zero earned historical credit.
- Council audit identities remain private. A newly approved member may have no WOM primary until joining/linking; a Clan Friend who also retains Member for access is intentionally excluded from CP and tenure candidates. The owner has assigned Clan Friend to the access-only account; rerun the private audit before asserting the new counts. A trial with no trustworthy role-event start remains held; do not backdate it.
- The real retained Dink screenshot was separately preserved in Apex and verified byte-for-byte on December 18. It is not a canonical verified game event or approved party allocation. Do not score it from a client-reported price.

### Current staged policy (not activation approval)

- Existing full members: preserve verified tenure and non-tenure roles; no grandfathered tenure ranks. Squire-based launch placement uses the highest consecutive qualifying rank after verified permanent migration credit. Missing or stale evidence is held, not zero. Direct full membership entry and successful trial graduation grant Duellist when the new membership workflow is activated.
- Trial graduation: current verified episode, completed pathway, 300 qualifying reviewed CP (cosmetic CP is lifetime-only), staff approval. At deadline, pathway-complete CP shortfall stays trial pending staff extension. No automatic extension or promotion.
- Prestige: Templar 18 months/8,000 CP/Master CA/25 KC each; Sovereign 24 months/12,000 CP/Master CA/50 each; Ascendant 24 months/20,000 CP/Grandmaster CA/100 each. CoX CM, ToB HM, ToA Expert and TFA; staff review for each. All lower gates remain in the draft.
- Only the 16 explicitly approved primary-bound permanent achievement keys may receive retroactive migration credit. Master + Grandmaster stack once each, Menaphite/Fortified ward is one 50 CP reward. Historical PB, drops, pets, KC and events are not migration credit. Displayed PB projections are not awarded balances.
- Drop rule remains 1M effective GP per CP, individual half-up rounding, 1 CP minimum and 250 CP cap per eligible owner; exclude verified guests from the divisor. PB new placement schedule remains 50/35/25/10/10; BOTW/ROTW 25 participation at 10/5 KC or 50 winner instead.

### Remaining launch gates, in order

1. Refresh Council evidence audit and primary/trial link records; hold individual unresolved cases rather than guessing account ownership or trial dates.
2. Reconcile main ancestry into the actual Apex and Sync integration branches and Raider/Council candidates. The recent reviewed Apex and Sync main changes are present in their candidate files (intentional staged policy/runtime differences remain); branch ancestry still diverges. Verify Raider and Council production drift separately. Full candidate CI and readback are required.
3. Revalidate the private retained Dink and manual proof paths, source-backed competition/attendance/recruitment/PB eligibility and authenticated trial deadline-extension/rejoin transport. Do not treat fixture validation or retained screenshots as actual independent acquisition/party evidence.
4. Freeze the exact approved policy digest and cutoff, generate a fresh private migration manifest, reconcile current ledger and canonical permanent evidence; review held cases and exact staff scopes. Back up the ledger and record current role/tenure snapshot, verify restoration. The older retain/cap cohort preview is not the selected migration plan.
5. Explicit Council approval for the exact CP batch, maintenance window and role authority handoff; execute only the separately authorized steps in CP_MIGRATION_REVIEW.md. Review actual ledger balances before generating role placements; no demotion based on missing or lower-bound evidence.
6. Confirm end-to-end application approvals, trial graduation/extension, /rank, reviews, event receipts and rollback; activate award/promotion/publication separately after explicit release authorization. Do not enable all flags merely because CI passed.

## Historical release checkpoint (December 18, 2026)

This is the current **inactive** proposal. Historical development notes below are retained for traceability and may describe superseded decisions. Use `contributions_ranking_draft.json` on `development/ranking-launch` for today's draft values, not the older prose or earlier PDF. The Council website proposal is on its separate `feature/ranking-system` branch.

### Confirmed draft rules

- Weekly competition participation: 25 CP at 10+ BOTW KC (all boss types) or 5+ ROTW KC gained within the published competition. A verified positive-KC winner gets 50 CP instead, not both rewards. Each owner is eligible once per competition; unresolved multi-account or qualifying identity evidence is held. This replaces earlier 25/5 boss minimums.
- Eligible drops: 1 CP per 1M effective GP, divide by distinct eligible Novus owners only (exclude guests from the divisor and awards), calculate half-up per eligible person after splitting, with a 1 CP minimum and 250 CP cap per eligible person per drop. Solo and duo require all eligible Novus members; larger parties may include at most one verified guest. Do not redistribute capped points. Keep unresolved item floors and conversions on hold. Earlier round-once, 2 CP minimum and whole-drop cap examples are superseded.
- Trial graduation: verified active trial episode, pathway completion, 300 net reviewed eligible current-trial CP and staff review. Cosmetics may be credited to lifetime balance but **never** the 300 CP graduation gate, even if acquired during the trial. Other retroactive or undated reward credit is lifetime-only. All approved CP and tenure carry into full membership without spending CP. Direct full membership entry is Duellist; the general automatic Duellist gate is not the trial graduation workflow. Deadline exception treatment remains pending Council alignment.
- Master CA 500 CP, Grandmaster CA 1,000 CP; both may be credited once for 1,500 total if independently verified. See the canonical 22-key fixed-reward table for kits, dusts and pet transmogs. Ava/fortified ward kits and unresolved GP floors require explicit policy decisions; do not invent a reward or fallback.
- /rank is the staged private member dashboard; /contributions is the staged standings. Neither is a basis for live promotions until authorization and verified sources are in place.

### Release checks still required

- [ ] Council confirms the final rank/tenure gates, disputed catalogue floors and outstanding reward choices, including trial deadline treatment.
- [ ] Configure and verify authenticated cross-project Sync/Apex evidence transport and exact identity/episode readback without exposing tokens or member data. Verify the member-scoped rank and trial CP projections against the authoritative ledger and roster.
- [ ] Capture a genuine eligible Dink observation (Vecs pilot), validate event identity, party and item, trusted Wiki quote and durable proof; prove safe manual fallback and no duplicate award. A healthy deployment or backup is not an end-to-end drop test.
- [ ] Verify source-backed attendance, weekly KC/competition eligibility, recruit attribution, PB and achievement proof, durable independent review and correction/reversal. Do not credit uncertain histories or retrospective drops.
- [ ] Run a read-only current-roster dry run and compare ranks, trial progress and next gates; hold missing evidence and explicitly review existing-rank grandfathering.
- [ ] Confirm staging/main reconciliation across Apex, Sync and Raider and final CI/readback. Retain rollback and recovery verification. No live CP award, role change or public contribution card until explicit launch approval.

As of this checkpoint the draft is unapproved, trial membership activation is false, and observe, award, promote and Discord-post activation flags are all false. Production Sync fixes are kept separate from ranking activation.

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
4. Add approved Wiki valuation/scoring policy, versioned awards, correction/audit workflow, and recipient-only rule. Avoid double-counting pets/cosmetics and ordinary loot events. Review season/tenure behavior for departures and rejoining.
5. Implement /points and /contributions with active member visibility, then future verified sources (WOM competition/progression, Raider attendance, Bingo). The current ledger ingestion is Dink-specific; additional source adapters require their own verified evidence and deduplication contracts.
6. Test with genuine sanitized fixtures; verify no Discord posts, DMs, role mutations, or disruption to other Apex features. Start with dry-run observations, compare against expected records, and enable scoring only after explicit approval.

No deployment or production writes are part of this branch.

## Tenure rank integration (new approved direction; thresholds pending)
- Squire remains the entry rank; subsequent ranks retain existing minimum tenure and require configurable lifetime contribution points. Both conditions must pass. Exact threshold and grandfathering policy require approval.
- No automatic downgrades for existing members, inactivity, missing evidence, or service outages. Proposed grandfathering retains current ranks at rollout; the next promotion uses both gates. Existing departure/rejoin tenure rules remain unchanged unless separately approved.
- contributions_rank_policy.py provides a pure eligibility preview and remaining days/points; it cannot mutate roles. Sync must consume authenticated, fresh Apex totals only after integration and dry-run validation. No production threshold values are set.
- Before migration: compare current tenure-only and proposed dual-gate eligibility, assess impact on real member cohorts, finalize scoring and rank thresholds, preview results to Council, and explicitly authorize activation.

## Ranking System branch (Council discussion draft)
The canonical development branch is feature/ranking-system; it inherits the previous Contributions work. Member-facing name: Clan Points. contributions_ranking_draft.json records the December 10 Council proposal, including provisional GP floors, cap, rewards, all nine membership ranks, approval levels and five skill-rank gates. Unresolved thresholds are null, not zero. All activation flags are false. The draft is not an approved live policy. contributions_ranking_preview.py computes hypothetical allocations and rank eligibility without Discord calls, ledger writes or role changes. The original six-rank helper is retained as legacy development code and must not be wired to live promotion. Before launch resolve catalogue group names into verified item IDs, confirm actual tenure logic with Sync, implement shared multi-member awards and manual/automatic reconciliation, actual Dink receiver and authenticated identity lookup, WOM activity ingestion, approval persistence and Discord UI. Skill gates must reuse existing full diary/CA verification, not counts alone. Existing ranks grandfathered as proposed; no rank creation or Discord posting authorized. Council changes should update the versioned draft configuration; final scoring and activation need separate explicit authorization.

## Shared Dink pilot and Dynamic Config
One clan-wide URL, not individual member tokens. Keep existing Discord notifications untouched during pilot. The receiver can use a trusted local JSON registry snapshot (generated_at Unix seconds, complete true, accounts with rsn/wom_id/discord_id/active/fingerprint). It rejects stale or incomplete snapshots, ignores outsiders and departed accounts, flags missing or mismatched fingerprints, ambiguous parties and absent KC; all observations remain unverified and no award is possible. The snapshot must be generated by a trusted Sync/WOM integration, which is NOT yet wired. Do not enroll hashes from unauthenticated incoming notifications. A protected /config/{token} endpoint serves only explicitly allowed non-secret loot settings for a merge-behavior test; no Discord webhook credential or URL overrides. The shared token is not individual authentication. Dink's own configuration merge behavior and actual payloads must be tested with Vecs. Before external exposure, add rate limits, a persistent isolated volume, authenticated fresh registry feed, restricted pilot scope and validated deployment start command. No production service or Discord changes. Do not serve the existing clan import file containing webhook credentials via a public config route.


## Dec 11: Staff approval and audit policy (Jeremy-confirmed)
- Council approval of the ranking expansion remains required; this note does not activate live contribution awarding.
- All automated/manual submissions (Dink, drops, splits, achievements and other eligible contributions) enter Pending Review. Automation calculates proposed points, verifies eligibility and evidence, and detects duplicates, but never credits points.
- Staff explicitly Approve, Deny or Request Correction. No self-approval, including staff who receive a split. Apply points atomically and idempotently only after approval.
- Original card updates with Novus animated green check, Approved by @reviewer, approval timestamp, points and recipient allocation. All review cards use Novus cyan #00A8E1. Denial/correction records reason and reviewer privately. Reversals are audited compensating transactions with reason and reviewer; never erase history.
- Preserve submission evidence and member contribution history. Exact valuation, point thresholds and final rank rules remain subject to Council approval.

## Staff-review ledger foundation
`contributions_review_ledger.py` implements offline, explicit pending review, immutable proposed allocations, revision checks, no self-review, approved-policy and active-recipient gates, atomic multi-member approval, idempotent actions, and audited compensating reversals. It has no runtime integration and does not replace the existing ledger in production. Before activation, wire verified staff and recipient identities, canonical evidence/source IDs, policy authorization, review card rendering and staff approval controls. The old direct-award draft must not be wired into live scoring.

## Dec 12: Public drop review
Dink is the primary submission source; optional manual /drop is fallback. Apex publishes the reviewable card directly in the existing public #drops channel. Preserve the drop embed and screenshot. Pending cards expose Approve and Deny to staff authorization checks; approve credits the verified allocation atomically, adds the Novus green check and removes both controls. Deny opens a staff-only reason modal. Record the reason, reviewer, evidence and zero-point decision durably, DM the submitter the reason and delete the original public card. If DMs are closed, record delivery failure privately for staff follow-up. Never delete before the audit is durable; retry failed notifications/deletions idempotently. Approved cards retain the cyan sidebar and green check with no buttons. No self-review, no repeat awards, no silent inference of solo/team or unclaimed wave rewards. Discord cannot edit another webhook's message with a bot token; verify custom receiver routing and message ownership before cutover, avoiding duplicate posts. No live activation authorized.

## Dec 14: Shared drop CP pool (superseded by later 250 CP decision)
The 200 CP cap applies to the whole GP-derived item reward before splitting, not to each member. The total is rounded once, then divided across the verified party (including confirmed guests, who earn no CP). Indivisible whole-point remainders go to the drop recipient and then stable Discord IDs. Preserve the existing minimum per share and individual fixed rewards. Card displays total allocated CP and each share. This remains an offline proposal.


## Dec 14: Membership transport and delivery recovery
- Apex now has a read-only schema-2 membership client using the existing restricted bearer-authenticated Sync transport. It checks the exact private endpoint, refuses redirects/proxies, bounds JSON, rejects duplicate keys and validates current member/trial eligibility and stable primary WOM IDs. No new member verification or point awards.
- The review ledger exposes a bounded restart-recovery page of unfinished card edits and private DM outcomes. Uncertain or failed DMs remain visible for reconciliation, not blind resend.
- Production Sync and Apex currently belong to separate Railway projects. Do not assume their private DNS networks are mutually reachable. Verify an authorized secure transport or same-environment topology before enabling either registry endpoint or making live requests. Do not publish an unauthenticated endpoint, move services, or distribute shared secrets as part of this staging change.
- Live genuine Dink evidence, durable screenshot archival, actual review delivery worker, membership transport verification and Council-approved activation policy remain release gates.


## Dec 14: Staged review delivery worker
- `contributions_review_delivery.py` processes committed approval/denial delivery jobs through explicit injected adapters, with bounded recovery pages, one worker per ledger and durable DM claims. It does not award points, start automatically or delete channels.
- Approval edits are retried idempotently after restart. Denial DMs are never blindly retried when delivery is uncertain; unresolved outcomes stay private for staff follow-up. Only a durably committed denial can authorize removal of its bound public card.
- Runtime integration must enforce a single worker, serialize reversals with delivery, validate exact bot-owned message identity, verify durable screenshot archive, and persist the approved card's original valuation and reviewer metadata. No live Discord adapter, scheduler, endpoint or scoring activation is included in this change.


## Dec 14: Durable screenshot evidence archive
- `contributions_evidence_archive.py` retains immutable screenshot manifests per event and revision in a dedicated SQLite database, with SHA-256 content verification and deduplicated bytes. Supports PNG, JPEG and WebP signature checks, up to four images and 8 MiB per image. Signatures establish format consistency only, not image authenticity.
- The staged delivery worker now requires a valid archive reference before any pending review delivery and rechecks it before card edits/removal. Missing, corrupt or mismatched evidence holds the job without touching the public card.
- Default logical byte capacity is 512 MiB (configurable); overflow fails closed, no automatic deletion. Before activation, choose a persistent volume with adequate physical headroom, private authorized retrieval, monitoring, backup and staff-approved retention policy. The live receiver still needs bounded screenshot extraction/validation and archival before binding a review card. Do not log image bytes or signed attachment URLs.


## Dec 14: Discord review delivery adapter
- `contributions_review_discord.py` implements the staged Discord edit, private DM and exact-message removal operations for committed review jobs. It checks Novus guild, drops channel, Apex bot identity, message ownership and non-webhook ownership before editing/removing. Only Discord Unknown Message (10008) counts as an already-removed card.
- The ledger persists the immutable GP valuation or fixed reward flag at message binding; approval re-renders from the original embed and allocation, with original evidence attachments, approved footer and no buttons. Missing valuation fails closed rather than guessing.
- No channel deletion API or public denial fallback is used. Runtime interaction handler, persistent view registration, durable reviewer avatar metadata if required, scheduler, live proof ingestion and explicit activation still remain. This adapter is not registered or deployed by this staging change.


## Dec 14: Persistent review interaction controller
- `contributions_review_controller.py` re-registers current bound pending review views by message ID, in bounded pages, and skips missing archived evidence. Explicit runtime installation is required.
- Review commits are serialized with delivery, use fresh Discord staff roles and (for approval) a fresh schema-2 membership snapshot, require a Council-approved policy version and preflight the complete approved card. Denial remains available without the membership service; no self-review or public response.
- Remaining: runtime installation and recovery scheduling, trusted live membership transport, genuine Dink evidence and safe publication/binding, durable reviewer avatar metadata, reversal UI reconciliation and explicit activation. No live changes authorized by this staging work.


## Dec 14: Opt-in Apex review runtime
- The staged runtime is packaged in the Apex Docker image and integrated into bot setup/shutdown. Default is disabled; only explicit recovery_only mode is supported, with an empty approved scoring policy set and a dedicated /data/clan_points directory on a mounted persistent volume.
- After Discord readiness, bounded pages restore pending review controls and reconcile committed delivery jobs every 60 seconds. Closing the bot cancels recovery and stops registered views. Logs contain aggregate recovery status only.
- Recovery mode can process previously committed deliveries and staff denials on existing bound cards; it cannot approve new points. No new submissions or backfill are ingested. Do not set the enable flag in production before single-replica ownership, secure transport, volume backups, and Council release approval are verified.
- Runtime tests cover the disabled default, volume guard, readiness, pagination and shutdown. Production settings and services are unchanged.


## Dec 14: Batched reporting, membership transport and competition staging
- `contributions_reports.py` uses only net reviewed points, current verified membership, and Eastern-time monthly boundaries. Profiles include trial/full membership and optional proposed rank progress supplied from verified tenure/rank data. Standings use competition ranking for ties and exclude zero balances and departed/ineligible identities. The staged `/points` and `/contributions` commands are guild-scoped, ephemeral, and require explicit installation and sync. The current command does not invent tenure or rank progress when the source is missing.
- Sync and Apex are separate Railway projects; both have one production replica and a 5 GB mounted volume. Their internal DNS cannot route between projects. Same-project private networking is preferable if a separately planned migration safely preserves volumes and uptime. An alternative disabled-by-default membership-only HTTPS listener (dedicated port 8094) and pinned-host TLS client are staged. This listener is isolated from the legacy registry route and uses a distinct 256-bit credential. Do not repoint the existing public domain (currently targets another port), expose the new listener, or set secrets until approved. Provision a dedicated HTTPS edge, review exposure and verify authentication/denial/freshness from Apex and the Dink pilot. No networking change was made.
- Schema-2 Dink pilot integration resolves current full members and trials without enrolling fingerprints from client claims. Known unlinked WOM accounts are held, known ineligible or absent accounts ignored, and stale snapshots fail closed. All observations remain unverified; the existing live pilot was not changed. Genuine sanitized payloads, independent proof, durable screenshot capture and safe bot-owned card publication remain required.
- `contributions_wom_competition.py` queues offline draft proposals from independently verified completed WOM results. Winners receive 50 CP instead of stacking participation credit; verified positive KC is required for winners. Participation earns 25 CP at 10+ BOTW KC (all boss types) or 5+ ROTW KC during the competition, one event/member key is replay-safe, and multiple positive linked accounts for one member are held pending explicit resolution. No scoring or historical backfill is activated. Actual WOM result fetching/verification, authorized competition classification and winner evidence must be wired before launch.


## Dec 14: Community contribution and launch preview batch
- `contributions_community.py` stages independently verified events, GEOTW attendance, hosting, learner teaching, recruitment, member of the month, monthly boosts, Bingo, tournaments and permanent achievement proposals. Canonical keys prevent duplicate awards across main/alt accounts and duplicate event sources. The policy rejects historical events except the explicitly permitted achievement list. Repeatable loot remains on the canonical drop workflow. No community sources are connected to production yet.
- `contributions_launch_preview.py` simulates the proposed membership and skill rank rules using the approved ledger, current verified roster, actual assigned ranks, completed tenure, verified achievement records and single-account prestige evidence. It separates trials, holds missing evidence, previews only the next promotion gate, and explicitly reports any proposed launch cap without authorizing role changes. Neither migration nor automatic promotions are enabled.
- Before launch simulation can use actual members, connect Sync's authoritative rank and tenure data and existing CA/Diary verification. Council must confirm launch caps, grandfathering, trial deadline handling and final policy. Community evidence adapters must obtain canonical source IDs and verified historical eligibility. No historical replay or production role change was performed.


## Dec 14: Authoritative Sync rank and tenure evidence
- Sync exports optional rank evidence from the same read-only membership transaction, using existing linked-account tenure snapshots (including verified long-gap resets and prior-service credit). The greatest independently earned eligible account tenure is used, never summed. Ambiguous actual rank roles and missing dates are held. Trial tenure is not inferred from WOM membership.
- Apex validates complete coverage and stable eligible Discord IDs before consuming rank rows for the migration simulator and proposed /points rank progress. Existing skill roles remain held-role evidence, not verification of a new CA or Diary requirement.
- The export is disabled by default and limited to the opt-in private registry. It is not exposed to the existing membership-only HTTPS listener or Dink pilot. Separate projects still require an authorized transport for rank evidence before a live cohort simulation. Trial pathway dates, CA/Diary proof, and prestige KC data require their authoritative sources. No production roles, tenure history or services were modified.


## Dec 14: Trial, CA and Diary evidence batch
- Sync reads current trial episodes, staff-confirmed start overrides and saved pathway classifications in its private rank-evidence export. A late observation is not a join date; a mismatched WOM identity is held. Trial completion is not inferred from timing or pathway classification. Existing trial verification supports trials outside the in-game clan; current CP schema 2 requires the linked account in the WOM roster, so coverage for those trials is unresolved and must be reconciled before launch.
- Current-day tracked RuneProfile CA snapshots must match the verified primary WOM ID/name. Apex validates this ownership and recognizes verified Master/Grandmaster achievements without conflating existing Discord roles with new achievement evidence. Prestige raid KC and staff approval remain separate gates.
- `contributions_diary_evidence.py` uses the existing Diary cog's proof-verified best records and rank-ready helper without refreshing proof links or granting roles. Missing membership evidence or changed proofs withhold achievement flags. This adapter is staged; it must be invoked explicitly by the eventual migration/report runner.
- Trial pathway completion, actual cross-project private rank-data access, source coverage, and current proof ingestion remain release gates. No historical achievement credit, migration or role changes have been applied.


## Dec 14: External trial coverage and graduation evidence
- Sync supports an optional external-trial profile lookup using existing saved primary links, verified Trial Member roles and matching current WOM ID/name. The external account list is separate from the in-game clan roster; only those verified trial primaries are CP-eligible. Apex validates that scope and Dink uses the combined verified account names. This is disabled by default via CP_EXTERNAL_TRIALS_ENABLED; no new verification or member roles.
- Optional private rank evidence can consume positive completion results from the existing ApplicationCog graduation checks, with matching pathway and active trial episode. Missing or expired completion evidence remains unknown. The proposed longer CP/tenure trial gate still requires Council alignment with the existing two-week Raid Trial deadline.
- A single-account prestige raid KC parser is staged and tested against stale, mismatched and missing WOM metrics. Live profile lookup and export of these metrics into Apex's prestige gate are not connected yet.
- Production configuration, live source checks and actual migration remain outstanding. No live awards, Discord changes, or external account enrollment occurred.


## Dec 14: Prestige retrieval and scheduled-event source
- Sync optionally enriches its private rank evidence with the same verified primary's WOM raid KC (CP_PRESTIGE_KC_ENABLED). At most four profile reads per refresh, two concurrent requests, short-lived cache, no redirects, matching ID/name and at most seven-day-old source snapshots. Failed or missing metrics remain unknown. The membership-only HTTPS and Dink routes do not export this data. Apex validates the exact four metrics and shows the proposed CA and KC progress on /points; staff gates are preserved.
- The existing Raider GEOTW scheduler creates a canonical Discord scheduled event with the GEOTW week marker and selected host. It does not track actual attendance. The staged Apex event adapter fetches the completed event by ID, validates the Raider marker/creator for GEOTW, requires independent current staff attestation of actual attendance and historical eligibility, deduplicates linked main/alt identities and stages the existing proposed CP rewards. Interest, poll votes and assigned host are not proof of participation. No event channels or messages are created.
- Staff attendance attestation capture and durable proof storage are not yet wired. The event adapter is not a registered live listener. Actual connectivity, historical membership proof and real cohort simulation remain release gates. No production settings, event records, roles or awards changed.


## Dec 14: Staff scheduled-event evidence intake
- The optional, guild-scoped `/eventcredit` command accepts a completed Discord scheduled event ID, actual attendees' Discord IDs, optional actual host, a bounded image attachment, and explicit staff confirmation of attendance and eligibility at the event. It resolves existing verified primary WOM identities and rechecks current staff authority. It is not registered or synced automatically.
- The immutable event attestation record binds the staff ID, event timestamps, roster, host, membership confirmation and screenshot digest to a content-derived key. Evidence retention occurs before pending proposal creation. Identical replays reuse the archive; changed evidence for an existing proposal is held as a conflict. An interrupted multi-member submission may leave some pending proposals; exact replay can recover them, and no points are granted by the intake.
- The source still requires independent staff review before credit. A screenshot format check and staff attestation are not independent game telemetry. Private staff evidence retrieval, the general non-drop review interface and final policy approval remain required. No Discord channel or production event has been changed.

- The separately opt-in `/eventreview` interface lists pending unbound event proposals in bounded pages and retrieves integrity-checked evidence privately for current staff. It is inspection-only; no live decision handler or approved policy is installed.


## Dec 14: Staging audit and release blockers
- Reconciled Sync main into the ranking branch (PR #54, merge 78be21b86e793fd9b98ed5bfa452f2ee3af92466), preserving 13 newer production fixes for application approvals and weekly prize claims. No merge into production main.
- Dink and WOM competition proposal adapters now require an explicit timezone-aware launch boundary, matching the community and event rule against historical CP backfill. Only separately authorized permanent achievement proposals have the historical exception.
- Apex configured recovery now takes an exclusive Linux file lock on the existing persistent volume before opening its CP databases. Shutdown stops the worker before releasing the lease. This protects overlapping recovery processes sharing that volume; production still requires one replica, verified mount semantics and tested backup/recovery.
- Blocking release issues remain: authoritative live rank transport across projects, genuine Dink fixtures and publication/binding, non-drop staff decision controls, live WOM results and remaining event/achievement sources, actual member migration report, Council policy/deadline alignment, and production end-to-end verification. No production feature flags or scoring changed.


## Dec 14: Independent event review audit
- Event proposals now retain their source attestor ID in the review ledger. The recipient, submitter and original attestor are excluded from subsequent decisions. Archived event evidence without a recorded attestor is held for reconciliation, rather than silently bypassing independent review. Private inspection also verifies that the archive attestor matches the ledger.
- Sync's earlier regression fixes passed CI (cb4112a25ee168bdae22db2fae3cdef9a53562a8). Production main has continued to change concurrently; PR #55 remains open for reconciliation into staging, not production. The equivalent short KC/navigation and immutable eligibility fixes have been preserved in staging. Resolve outstanding conflicts and re-run the full suite before any release.
- Non-drop decision UI, actual data transport, Dink intake and Council approval remain release gates. No live CP or Discord changes.


## Dec 14: Evidence freshness and correction audit
- Independently attested proposals cannot use the generic recipient correction path to replace proof, recipients or valuation. Dedicated independently authenticated correction intake remains required; existing correction-state records are preserved.
- Scheduled event intake rechecks current staff authorization and membership freshness after external event lookup and evidence archival, before proposals are created. Revocation or expiry holds the intake without credit.
- Sync reconciliation: as of production c68466d8e19808a24ae548114512e497956b8109, all four files affected by the remaining five production-only commits match staging byte-for-byte, including the prohibition on publishing to the old rules channel. Sync validation passed on 75b344dfbc3df012c40a50134276467ea0fdfed9. PR #55 still reports a merge conflict in branch ancestry; no forced ref changes or production merges were performed.


## Dec 14: Independent non-drop event decision adapter
- Optional /eventdecision records approval, denial or correction requests against a specified pending event revision and verified archive reference, with current independent staff authorization. It requires an unbound event proposal in the ledger transaction; a concurrently attached drop card or changed evidence prevents the decision. Draft versions cannot award points. For an explicitly approved future policy, the current verified primary must match the archived attendance/host record and current eligibility.
- The command is not installed or synced by default. Decision results are private to staff; no public event denial, new channel or automatic role change. Dedicated corrected-attestation intake and recipient notification/reconciliation remain outstanding. Other non-drop sources still require verified review adapters.
- Prior evidence freshness regression and full Apex validation passed on 9169020ca4aef7e10a173f0b347068c0d357bda9. New decision tests cover stale revisions, mismatched evidence, revoked staff, self-review, draft policy and single-credit replay using isolated fixtures. No production points or Discord changes.


## Dec 14: Event proof correction and private notification staging
- /eventcorrect supports an explicit proof-only replacement for a correction-state event proposal by its original current staff attestor. It preserves recipient, event, roster, award and policy, retains both proof revisions, and requires a matching current primary plus fresh membership. The original attestor remains excluded from review. Changes to recipients, values, event scope, or replacement by another attestor require separate staff reconciliation; the generic correction API cannot bypass this boundary.
- Unbound event decisions create a private recipient notification record atomically with the decision. A staged worker claims delivery durably before DM, avoids repeated or uncertain sends, and holds outdated decisions for staff reconciliation. It uses generic recipient-facing status text rather than internal staff reasons. No public fallback, command registration or scheduled delivery was enabled.
- Production activation requires the single-owner runtime, notification integration and handling of failed/ambiguous receipts, other verified non-drop source adapters, actual connectivity, migration and approved policy. No live scoring or Discord changes were made.


## Dec 14: Notification runtime and weekly source integration
- Optional CP_EVENT_NOTIFICATION_RECOVERY_ENABLED connects bounded private event notification recovery to the existing exclusive-volume runtime. Both runtime and notification flags are off by default. No command or scoring policy is activated.
- Sync's opt-in private /contributions/competitions endpoint reuses already published BOTW/ROTW winner records and the existing complete WOM standings parser. It requires a configured launch date, revalidates the unique published winner, rejects inconsistent participant identities and negative gains, and limits fresh reads to eight recent results with two concurrent requests. Coverage is for the selected bounded window, not a historical backfill.
- Apex validates authenticated weekly result snapshots and retains a content-addressed final result plus historical eligibility attestation before staging proposals. Membership must be independently verified for each positive participant; missing historical eligibility and attestor-owned credit are held. The authenticated BOTW/ROTW activity classification is still required; standard and long/wave boss types share the same 10 KC participation minimum. Staff intake and review of competition-specific evidence remain to be connected; no automatic scoring.
- Railway read-only audit: all four production projects and the Dink pilot are on main with SUCCESS deployments, one replica each and no staged changes. Sync and Apex are separate project environments; their private DNS cannot connect. A dedicated authenticated cross-project transport or a carefully planned co-location is still required, including private rank and competition data scope. No new public domains, credentials or production flags were configured.


## Dec 14: Separate Apex evidence transport and competition review integrity
- Optional CP_APEX_EVIDENCE_HTTPS_ENABLED provisions a separate Apex-only listener on 8095 with a distinct 256-bit bearer token, strict route scope, authenticated request limits and no access logs. Rank evidence and competition results use this scope; the Dink membership-only listener remains separate and cannot return private rank evidence. Apex validates the configured Railway TLS hostname, exact endpoint and bounded JSON payload; it does not fall back silently when required rank evidence is missing. No listener, public domain, credential or production deployment has been enabled.
- Competition review now loads the content-addressed archived result, verifies proposal identity, timestamp, attestor and current linked account, and recalculates the draft CP amount. Generic corrections cannot replace attested competition evidence. The command/interaction adapter and independently retained historical eligibility proof remain necessary before live decisions. The draft cannot award CP.
- Activation still requires explicit approval of the cross-project edge and credential distribution, live authenticated checks and an approved policy. No production scoring, roles, permissions or channels changed.


## Dec 14: Competition staff workflow and cohort preview
- Explicit guild-scoped /competitioncredit, /competitionreview and /competitiondecision registration is staged only. The staff adapter reads authenticated final standings, retains historical membership screenshot proof scoped to competition, classification, WOM IDs and attestor, verifies the archived digest at review, and records independent draft denial or correction. Approval is intentionally unavailable until an approved-policy valuation path exists. Competition correction resubmission remains a separate release gate.
- Migration preview now optionally calls the existing Diary proof verifier (resolve_links=False), with bounded concurrency, timeout and snapshot freshness checks. Missing/failed/skipped lookups do not qualify achievements. The report counts failed or skipped lookups; this is not proof of actual live data coverage. No actual cohort has been loaded.
- Railway readback confirms Sync's existing public domain targets port 8093. The new dedicated Apex-only port 8095 has no domain; do not repoint the existing service. Live cross-project verification requires a separately approved endpoint and dedicated credentials. Council website source remains to be located and aligned with the approved draft. No production registration, scoring, roles or channels changed.


## Dec 14: Automation-first interface consolidation (supersedes proposed standalone commands)
- Removed standalone registration functions for eventcredit, eventreview, eventdecision, eventcorrect, competitioncredit, competitionreview and competitiondecision. These were never production commands. Retained verified evidence, review, decision and correction services for existing event cards and a consolidated staff interface. Member-facing points/contributions reports are unaffected.
- Existing exclusive CP recovery runtime can automatically collect authenticated published weekly standings every 15 minutes with CP_WEEKLY_OBSERVATION_ENABLED=true, dedicated Apex evidence transport and explicit CP_LAUNCH_AT. It records immutable observations, deduplicates replays, retains changed standings as conflicts and excludes prelaunch results. No submissions, awards, role changes or Discord messages result from capture alone.
- Next integrate source-backed historical eligibility and event attendance into existing native workflows, and route unresolved cases to a consolidated staff review surface. Do not create standalone staff slash commands for individual contribution types. All production activation and Council policy gates remain unchanged.


## Dec 14: Automation-first CA integration and production PB reconciliation
- Optional CP_CA_OBSERVATION_ENABLED uses the existing verified RuneProfile rank export on the Apex-only transport to stage permanent one-time Master (250 CP) and Grandmaster (500 CP) proposals. Grandmaster stacks with Master under the Council draft. Evidence records preserve the first observed timestamp, not the unknown acquisition date; current primary changes or policy conflicts are held. No live awards, promotions or slash commands. Requires explicit launch boundary and separate review/approved policy.
- Automatic weekly observation and obsolete command removal passed full Apex CI. Recruitment is currently a free-text application referral, not a verified recruiter identity; do not award recruitment credit from text alone.
- Reconciled the current Apex production PB rules and retired command list (main f36b02469f4c57358f8f3d3e476313bf95a79728) into staging, preserving only the existing staged CP startup/shutdown blocks. Both affected PB regression tests were copied only after verifying they were unchanged in staging. PR #38 is not merged in Git history; final branch ancestry reconciliation and CI remain required. Sync has 12 main-only commits to reconcile.
- No production endpoints, flags, live scoring or Discord channel changes were made. Live connectivity, genuine Dink data, attendance and historical eligibility automation, and actual roster migration remain gates.


## Dec 14: PB contribution source (new policy proposal)
- CP_PB_OBSERVATION_ENABLED optionally reads the existing persistent Apex PB database through a read-only connection. No new commands or approval workflow. Captures staff-approved, postlaunch dated PBs, validates native activity/variant/team size, archived proof and fresh current participant identities, and retains changed evidence or revoked approval as conflicts. Unknown teams, missing proof and same-day launch timing ambiguity are held. Does not infer historical eligibility from current membership.
- PB CP amount, first submission versus improvement eligibility, podium bonus and per-member repeat limits are pending Council policy. Native PB leaderboard 5/3/1 scoring is unchanged. Observation cannot grant CP, and no PB points are included in migration totals. All activation flags remain off in production.


## Dec 14: Agreed PB CP schedule (supersedes the pending PB amount)
- Council draft includes 1st=50, 2nd=35, 3rd=25, 4th=10, 5th=10 CP; no credit outside Top 5. Nonstacking full reward per eligible participant, with genuine personal improvement in the same activity and variant. Native Apex leaderboard 5/3/1 scoring is unchanged.
- With the existing PB observation flag enabled, native approval stores a content-addressed CP candidate in the same PB database transaction, freezing placement using the existing competition-rank tie behavior and each player's prior approved best, including prelaunch PBs for comparison only. A later faster competitor does not change the original candidate. Multiple approval snapshots or mismatched proof require reconciliation; no historical eligibility is inferred. Prelaunch runs receive no CP.
- Repeat cooldown remains unspecified (null); no arbitrary cooldown was imposed. The approved-policy award adapter and historical membership verification remain necessary for activation. No production changes, new commands or live awards.


## Dec 14: Production reconciliation and historical source boundary
- PB reward regression suite and full Apex validation passed for the 50/35/25/10/10 draft. Reconciled Apex main b52814152050fc7e2ca2f601fd9413347a342406 PB rules numbering fix and matching test without replacing the staged CP approval transaction or changing scoring.
- Reconciled Sync main 652ee8b000f58762168257f9f93e40bbe85f62dd: seven updated files, including weekly competition publication, native ticket policy, startup/command cleanup and prestige button readback. Three other changed files already matched the pinned main. Full Sync CI passed. PR #55 and Apex PR #38 remain unmerged in Git ancestry; no force pushes or production merges.
- Existing tenure_observed and tenure_activity rows provide in-game/WOM stint evidence, not independent historical Discord identity/role continuity. Trial analytics provides separately recorded role-event episodes; late/observed starts are not exact historical start dates. Do not treat effective cumulative tenure, manual credits, current role possession, or a free-text RSN as historical membership proof. Use the recorded evidence for reconciliation; automatic historical CP approval remains gated on trustworthy account and eligibility-at-event evidence.
- Remaining release gates: live authenticated transport, genuine Dink fixtures, verified historical eligibility, existing-event attendance and recruitment attribution, actual cohort simulation, Council draft alignment and final branch ancestry. Production scoring, roles, permissions and channels remain unchanged.


## Dec 14: Prospective membership observations and Dink readback
- Sync's dedicated Apex rank evidence path can optionally retain point-in-time eligible Discord member/trial and stable WOM link observations in /data/cp_membership_observations.sqlite3. CP_MEMBERSHIP_OBSERVATION_ENABLED is off by default. Rechecks Verified and current eligibility roles plus the stored links after enrichment, with bounded capture cadence and content digests. No automated deletion or backdated records. Storage capacity requires explicit retention review. Exact observations only; do not infer uninterrupted eligibility across gaps, role changes, account changes or outages. No new endpoint exposing historical rows.
- Sync CI passed at 67f12d200984448d2e27edb5a33157f46c0f5ead. Apex full and Contributions validation passed for reconciled PB modal formatting at f2dfc9b46e70dbcdba17b88562d1f6f6b3610d53.
- Railway read-only check: Apex and Dink Pilot are deployed successfully from main, persistent mounts intact, no staged changes. Recent Dink logs show observation-only startup, verified SQLite backup snapshots, and a stored observation with screenshot=True at 03:52 UTC on Dec 14. This establishes receipt and storage, not genuine payload provenance, participant identity, item valuation or end-to-end CP eligibility. Obtain an authorized sanitized real payload fixture before approving intake. No production configuration changed.


## Dec 14: Native GEOTW attendance, recruitment and Council reconciliation
- Raider ranking branch contains the disabled-by-default CP_GEOTW_ATTENDANCE_ENABLED native event-card attendance button. It retains independent staff-attested actual participant IDs, actual host and screenshot, bound to an unchanged completed scheduled event. Discord RSVPs are not attendance. Changed evidence is held for reconciliation. Existing event publication remains the fallback; no new commands. Full Raider CI passed at 8911f016c1f7e2b69ee9e60fafced66bb0e01788.
- Sync optional CP_RECRUITMENT_OBSERVATION_ENABLED captures explicit Discord referral IDs from the existing private application after a successful new full-member approval and verifies distinct stable primary identities. Stores unverified claims only; free-text names, test approvals and already-full-member approvals are excluded. No role/approval workflow blocked by capture failure. Full Sync CI passed at f8fa452a8603da8b553303e47120c33075d213d1.
- Council ranking branch adds agreed PB placement CP to the visible table and searchable catalogue. RANKING_POLICY_RECONCILIATION.md records actual conflicts between site and inactive Apex JSON (direct entry/trial gate, loot floors, extra cosmetics and repeat limits). Older companion PDF is marked as earlier proposal; final PDF and policy alignment remain pending.
- The source captures are not yet connected to authorized CP intake: cross-project evidence transport, historical eligibility and independent exception review still required. No production deployments, public endpoints, scoring, permissions, roles or channels changed.

## Dec 14: Superseding drop cap decision
Jeremy revised the drop rule to **250 CP per eligible person per unique drop, after splitting the uncapped GP-derived pool**. This supersedes every earlier 200 CP whole-drop or individual-cap example. At 1M GP per CP, a 1B trio has a 1,000 CP raw pool, individual shares of 334/333/333, and final awards of 250 each (750 total). A 1B five-person drop yields 200 each. Guests remain in the denominator; their shares and points above the cap are not redistributed. Retain the existing round-once, recipient-first remainder and 2 CP individual minimum rules. Fixed achievement rewards and PB scoring are unchanged. Old draft drop proposals calculated under the former cap must be reconciled before any activation; do not approve or silently rewrite them. Both website and scoring code are staged; the earlier PDF remains outdated. No live CP, role or Discord changes.


## Dec 14: Exact item identity audit
- Documented 67 item IDs across all 59 listed loot catalogue rows, including four vestiges, four Soulreaper axe components and three Sunfire armour pieces. Sources: indexed OSRS Wiki item records, its GE ID table and OSRS Index mirrors for three vestiges. The Wiki bulk pricing mapping endpoint remained inaccessible. All source links are recorded in contributions_catalogue_identities.json.
- Canonical variants include damaged Torva, uncharged raid weapons, base Avernic treads (a direct Doom drop, not the old proposed catalyst), and unfortified Masori. Nine untradeable component entries remain held pending a valuation conversion decision; item IDs alone cannot establish that a drop occurred or was claimed.
- Catalogue preview resolves only an independently verified encounter group and exact item ID with a matching draft floor. Missing or disputed floor, unverified encounter, unknown item and component conversion all hold. This remains offline, not wired to live intake. The 250 CP individual cap is unchanged.
- Earlier complete catalogue comparison passed both Apex CI suites at dbcafaf342c8113779468a11e7794e8c3939e95e. New identity tests and packaging validation are separate. No production changes.


## Dec 14: Catalogue-bound Dink draft valuation
- Both identity/packaging validation suites passed at d9914525214b7162a9209a4edf8f86d64983c6b7.
- queue_catalogued_drop resolves an exact item/group through the draft catalogue, requires independently authenticated staff/encounter inputs and computes a fresh Wiki quote from trusted price data. Unknown items, source mismatches, unresolved floors/components, stale prices and unverified evidence hold. Client-displayed prices are never the valuation input. The Wiki v2 /latest route is documented in the Wiki real-time prices API documentation; no successful live quote retrieval was established in this batch.
- Atomically retains the original proposal's policy digest, effective GP, price and quote times, floor, participant identity mapping, raw CP pool and individual 250 CP cap. Conflicting replay is rejected even if the same capped awards would result. Bound card GP must match retained valuation, and source attestors and participants cannot decide their own drop. Draft policy remains unapprovable. Generic legacy preview remains offline and must not be exposed as a live intake path.
- New integration tests cover a 1B trio with two eligible Novus owners and a guest (250 each, 500 total), replay, missing evidence, wrong card value and zero committed CP. Live independent attestation, real Dink payload provenance, price fetching/cache runtime, historical eligibility, transport and Council floor resolution still gate activation. No production deployments or channel changes.


## Dec 14: Cached Wiki prices and native PB approval audit
- Wiki bulk quote retrieval rejects redirects, non-200/non-JSON responses, duplicate JSON keys, nonfinite constants and bodies over 8 MiB. Shared WikiPriceCache coalesces concurrent fetches, uses five-minute refresh and one-minute retry cooldown by default, and discards expired snapshots on fetch failure. UTC quote times remain subject to the existing freshness check. Cached results are copied so callers cannot mutate the shared price data. Both cache test suites passed at 8376a1b2cecf811f25ced719ea4c93011a204ca4.
- queue_catalogued_drop_cached connects the cache to the existing offline catalogue-bound draft queue. It checks the encounter and staff identity before network retrieval and checks current membership freshness again at submission. No runtime registration, network credential, scheduled fetch or production flag enabled. Live successful Wiki receipt remains unverified.
- Audited Store.change against Store.ranking and PB review projection: identical exact guild/category/activity/variant bracket, unique solo/team selection and competition rank ties. Added explicit candidate tick-time and prior ID validation plus an actual SQLite native approval integration test with capture enabled/disabled, independent review, ties, individual improvements and replay. Full native test result pending at time of commit. Existing 5/3/1 leaderboard and approved 50/35/25/10/10 CP schedule unchanged.
- Remaining gates: verified production transport, authorized real Dink intake, historical eligibility and final valuation policy, member dry run, Council activation. No production changes.


## Dec 14: Cross-bot evidence transport readback
- Native PB transaction integration passed both Apex validation suites at b207ef874fd6d04503afe5b78e001beb3769d695.
- Sync staging bounds the membership request (including lock contention) to 28 seconds against Apex's 35-second HTTP socket timeout. Upstream roster fetch and optional trial/prestige enrichment use a shared budget. Incomplete optional rank evidence stays unknown; an unavailable required identity snapshot returns 503. These are safety bounds, not measured production latency.
- Cached membership is checked against current linked account records and Discord role state before reuse. Role changes invalidate cached rank evidence; eligible identities missing Verified are held at the export boundary. The WOM snapshot's original observation timestamp is preserved. Rank snapshots recheck identities/roles following enrichment.
- Added transport deadline and cached readback regression tests at e41183d2d8d3d7995008da25335f1d0dbde23804. Full Sync validation pending. Existing private and dedicated scoped TLS routes remain off by default. Actual inter-project transport and live member coverage have not been verified; no production listener, credential, port, domain, role or channel changes.

## Dec 15: Upper-rank approval wording
- Templar, Sovereign and Ascendant now share the draft `staff` approval gate, matching the Council portal. All three continue to require manual review even when CP, tenure, CA and raid KC gates pass. No live staff permission changes, rank promotion or award activation. Other unresolved policy choices remain open.

## Dec 15: Trial CP carryover and graduation preview
- Website candidate uses 300 net approved CP earned in the verified current trial window, pathway completion and staff review; no additional minimum tenure. Graduation consumes zero CP. All approved CP and tenure are retained; changing membership status does not change the stable Discord-keyed ledger. Direct entry remains unresolved and the old general Duellist gate is not activated.
- Offline launch preview now holds missing or expired trial windows rather than substituting lifetime CP. Current episode start and effective deadline must come from authoritative Sync evidence, including approved extensions. Exact timestamp transport and verified episode continuity still need integration. No live role changes, scoring, production deployments or permissions changed. All policy activation flags remain false.

## Dec 15: Staged exact trial-window transport
- Sync staging `a7c51ef69e033b2f8fa0d019f341666d078d6fc9` exports role-observed active trial episode dates, not an earlier pathway/WOM start, and honors the existing matching deadline extension. Late-discovered or ambiguous episodes and mismatched primary identities remain pending. Rechecks timing on cached and freshly enriched rank snapshots. Completion evidence must bind to the same episode. Apex strictly validates and parses the optional dates for the offline preview. Legacy snapshots remain pending. No endpoint or production flag enabled; live authenticated transport and source evidence remain unverified. The draft approval/award/promote flags remain false.

## Dec 15: Trial cosmetic credit distinction
- Verified eligible trials may earn the same fixed rewards as full members, including retroactive eligible unlocks (Masori crafting kit staged at 50 CP alongside Infernal cape 100 CP). Lifetime CP is retained. Prior or undated cosmetic/CA credit never counts toward the 300 CP current-trial graduation gate, even when reviewed during the trial. A newly acquired cosmetic/achievement can count only if actual acquisition in the verified trial window is independently attested. The read-only ledger preview requires revision-bound acquisition evidence for cosmetics/progression; old rows without such evidence are lifetime-only. The trusted live acquisition adapter and retroactive claim verification remain release gates. Other conditional kit rules are unresolved. No activation.

## Personal rank dashboard
- Replace the planned, uninstalled /points command with /rank (private, self-only, guild scoped); preserve /contributions standings. Existing private profile primitives remain for compatibility. Show verified primary RSN, actual held rank, completed tenure, lifetime approved CP, next gates, and an estimated time to eligibility. Trial members see current-episode CP separately and pathway completion. Estimate uses up to 28 days of net recurring approved CP, excludes permanent unlocks, pets and progression awards from pace, requires at least seven days of observed activity and two award dates, and respects remaining tenure; missing CA/KC, pathway or data prevents a definite prediction. Staff approval is not guaranteed. No registration on production or activation.

## Dedicated trial CP projection
- Staged optional Apex port 8096 POST /contributions/trial-projection, with separate 256-bit bearer token and exact member/episode payload. Existing ledger opened in SQLite read-only/query-only mode; absent DB fails closed. Background read-only refresh fetches authenticated Sync rank evidence; incoming requests never call Sync synchronously. Stale or missing snapshot, mismatched episode, or unavailable ledger returns unavailable, not zero. No recovery runtime, scoring, role mutation or Discord messages required. Listener disabled by default. Separate edge/secret provisioning and live test remain unauthorized and incomplete.

- Transport hardening: trial/lifetime totals now use one member-scoped SQLite snapshot, eliminating mixed balances during concurrent approval/reversal. Reject duplicate JSON fields and slow bodies. Added real local HTTP route test with read-only fixture ledger, authorized/unauthorized requests, wrong episode, malformed/oversized input, out-of-scope route and missing snapshot; verify no database-byte change. No real Railway edge or live ledger touched.

- Staged /rank and /contributions registration now has independent CP_RANK_REPORTS_ENABLED flag. Exact Novus guild, existing persistent read-only ledger, separate rank evidence credential and pinned Railway HTTPS origin required. No award/recovery worker startup needed. Registration occurs after global commands are copied into the guild and before existing guild sync. Feature remains off; no live command or policy activated.

- Connected confirmed DT2 vestige and staged Soulreaper component conversions to the offline Dink catalogue review path. Use actual completed-item Wiki quotes, preserve raw quote ID/value and conversion parameters in immutable review evidence, hold missing/stale quotes or unverified encounter, apply the existing split/cap. No automatic awards. Mokhaiotl cloth and other unresolved catalogue floors remain held. Added regression tests for all eight DT2 item IDs and 50M vestige floor.

- Personal rank progress accepts optional authoritative effective calendar tenure date from Sync, validates consistency with the snapshot completed-month count, displays months and remaining days, and uses the exact calendar anniversary for the tenure portion of ETA (legacy snapshots retain approximate fallback). No new rank gates or live settings changed.

## Dec 18: Acquisition collision guard

The staged verifier now holds different canonical event IDs that share the exact independently attested acquisition timestamp, recipient WOM identity and item ID, even when the proof image differs or sources differ. This is a conservative collision check, not automatic deduplication or game telemetry. Legitimate same-timestamp acquisitions need independent reconciliation; changed timestamps can still evade this guard and require canonical source review. The reservation is checked inside the proof archive transaction before ledger submission. Exact event retries remain idempotent. No production scoring, flags or permissions changed. The current Council draft and calculator use the Novus-only divisor as already implemented in the staged scoring code; previous guest-inclusive prose is historical, not current policy. A genuine eligible Dink receipt is still needed to establish end-to-end reliability.

## Dec 18: Vecs pilot readback audit

The isolated production Dink pilot was observed healthy on the Dec 14 deployment. Railway logs show two real accepted observation receipts with retained screenshots: Dec 13 22:52 ET and Dec 16 18:53 ET. The deployed log deliberately omits event type, item, account and screenshot contents, so neither receipt can yet be classified as a qualifying loot acquisition. The currently deployed pilot accepts multiple event types and has seven-day observation retention on new intake; preserve the receipts through authorized readback rather than assuming they are loot. The private authenticated, one-WOM-account export is staged only and not deployed; production does not expose an observation read endpoint. Added a regression fixture recreating the deployed pre-export SQLite schema and verifying that existing receipt rows and screenshots survive readback migration byte-for-byte, with foreign/non-loot evidence omitted and no trust upgrade. No production deployment, CP, channel or role changes.


### Verified member departure policy (December 18, 2026 ET)

Every confirmed departure/rejoin after the policy takes effect resets tenure immediately to the new stint, whether the gap is minutes or days. Separately, preserve earned CP for the first confirmed gap of at most 48 hours. If the first gap exceeds 48 hours, or any subsequent verified departure/rejoin occurs, reset earned CP. A name change or unverified roster omission never counts as a departure. Keep verified one-time cosmetic kits/upgrades and exact permanent achievement keys for lifetime CP only. Do not retain pets, split drops, PBs, events, or other earned CP from prior stints. Do not erase approved or reversed historical receipts. Pre-reset pending submissions approved later cannot restore forfeited earned CP. Shared loot remains credited to other recipients.

The staged ledger stores immutable verified rejoin episodes, including first grace. Current reports and trial-window/pace calculations use the reset-aware view. Initialize ReviewLedger to migrate before opening the read-only projection. The trusted Sync transport must supply chronological, complete, identity-verified **member-wide** departure evidence; a name change, missing roster entry, or single alternate account leaving is not proof. No automatic cross-service transport is activated by this change. Do not enable CP ranking until Council approval and end-to-end validated reset ingestion.


### December 18 live authorized Vecs receipt readback

Production Dink Pilot deployment 774d3f96-b582-48a6-af6a-257667622957 succeeded with observation-only mode and the explicit DINK_PILOT_READBACK_ENABLED setting. The startup diagnostic used the signed registry/current enrolled Vecs account, opened both databases query-only, mounted no new HTTP route and logged only bounded numeric receipt metadata and proof integrity. Two scoped receipts remained: one COLLECTION and one LOOT, with screenshots present for both. The December 16 18:53:11 ET loot receipt had one Mokhaiotl cloth (catalogued item ID 31109), quantity 1, client-reported value 37,148,772 GP; its retained PNG decoded and verified. No raw payload or screenshot was exported. This establishes real receiver ingestion and local proof readback, NOT independent event identity, actual party, Wiki price, eligibility, or CP. The catalogue marks its component valuation unresolved; Council proposal floor is 50M and no award should be invented. The original receipt remains subject to seven-day intake retention; the exact screenshot and bounded receipt metadata have subsequently been copied to a separate private archive on the pilot volume (see below). Complete independent archive delivery and staff attestation before treating this as an end-to-end validated drop. No balance writes occurred.

Production Sync and Apex authenticated cohort refresh classified the outstanding holds: one invalid full-member primary WOM ID, and one trial with an unverified role-event start. 117 full members compared and six verified linked trials; five trial windows established. Use the existing private Council /rank Evidence Audit for identities; no automatic assignment, inferred start date or promotion.

### Trusted rejoin handoff (staged)

Production read-only preflight on December 18 confirmed unauthorized HTTP 404, invalid nonce HTTP 400, and authenticated HTTP 200, with 123 recorded owner bindings, no verified completed episodes and no balance writes at observation time. This is transport and ownership-baseline evidence, not proof of a real subsequent reset. Full cohort probe compared 117 full members and identified one unresolved primary link; Sync independently reported five verified and one unresolved trial window. Vecs' private rank render succeeded. The ranking stays inactive.

Sync main captures stable pre-departure ownership evidence independently of the new ranking. The separate Sync export requires `CP_REJOIN_EXPORT_ENABLED=true` and a dedicated 64-hex `CP_REJOIN_EXPORT_TOKEN`. It returns only bounded, complete immutable verified histories and a count of held owners; ambiguous history is not inferred or exported. A verified multi-account absence is the overlap of all linked-account absences; a continuously present linked account disproves an alt-only absence. A verified first grace episode is part of the history.

Apex recovery runtime can import this source only with `CP_REJOIN_IMPORT_ENABLED=true`, `CP_REJOIN_POLICY_APPROVED=true`, the matching credential and exact `CP_REJOIN_EXPORT_HTTPS_HOST` / `CP_REJOIN_EXPORT_HTTPS_URL` ending in /contributions/rejoin-evidence. The channel remains disabled until launch approval. The transport uses TLS with no redirects/proxies, a request nonce, strict freshness and JSON limits, current independent membership, and an atomic complete-history transaction per member. Conflicts do not mutate balances. Never enable ranking before validating the authenticated live handoff and reviewing held owners. Unresolved multi-account evidence and missing pre-departure ownership histories remain staff reconciliation cases.


### December 18 private receipt preservation verified in production

Novus-Apex main `02b50aa418133c9628c816b93bf006b4c535adfa`, Dink Pilot deployment `bb0c8430-4526-4f52-aa24-69f3c60a99fa` and Apex deployment `11fe9ef7-ae9f-409d-b522-944ef1b94451` succeeded. At 14:29:36 ET the authorized pilot runtime recorded one verified private archive, exact original screenshot bytes (1,728,084), and independently verified local SQLite backup. Receipt identity: Dec 16 18:53:11 ET, item 31109, quantity 1. Archive survives original observation expiry; the one-time capture flag was disabled for future redeploys after verification. Both copies are on the same Dink Pilot volume, not a verified cross-volume or Discord-thread backup. No public posts, CP ledger writes, ranking activation, or inferred valuation. This confirms reception and private preservation only; the durable Apex review archive transfer, proof mirror, independent event/party verification and approved Mokhaiotl valuation remain launch gates.

### Owner decisions — 2026-12-18 (ET)

- Completed pathway but fewer than 300 qualifying trial CP at the verified deadline: retain Squire trial status and route to staff for an approved extension. No automatic extension, removal, promotion, or loss of earned CP. Existing independently verified pathway failures remain a separate process. The inactive preview exposes this outcome; Sync’s actual extension and expiry paths must be validated before activation.
- Ava’s assembler ornament kit and Zulrah mutagens: excluded from both prospective and retroactive CP at launch. Neither is a configured fixed reward.
- Catalogue alignment: 59 unique rows and 22 fixed rewards agree with the current Council draft. Mokhaiotl cloth requires verified gauntlets and bracelet quotes, with a 50M GP floor on the derived amount. Real receipt import and independent party/encounter verification remain separate release gates.
- Existing production CP/role/ticket behavior remains unchanged.

### December 19 launch preview and migration safety audit

- Authenticated expired trial-review windows no longer break the cohort preview. They are explicitly separated from current-window graduation eligibility; pathway completion is not inferred, and only approved CP earned before the exact deadline is shown for staff review. Lifetime CP remains unchanged. /rank displays the expired deadline and review requirement rather than projecting a rank-up date. Cohort totals and trial CP are read in one ledger transaction.
- Schema preflight now requires the rejoin history table and the exact current-balance reset view. An older or missing view is not a compatible schema; both normal ledger initialization and read-only trial projection refuse incompatible existing balance views without rewriting them. A future migration requires a separately reviewed backup and reconciliation, not silent replacement.
- Staged only. No live ledger edits, role changes, scoring activation or deploy. Existing Council grandfathering policy remains unresolved; the comparison remains read-only.


## December 19: selected migration policy (inactive)

- Existing full members start from Squire and retain verified tenure and full-member access. Use only eligible, verified, one-time retroactive achievements to calculate the highest consecutive qualifying rank; prestige approvals remain staff-only. Preserve separately held skill and staff roles. Trials remain on their existing workflow.
- The earlier retain-current and Inquisitor-cap scenarios are historical comparisons only. Do not use lifetime drop, pet, KC or event balances for launch placement.
- Canonical approved permanent credits and independently verified same-primary CA candidates are deduplicated in a read-only preview. Missing cosmetic inventory, disputed or inconsistent awards require review; the provisional distribution is not a final assignment. Require a complete private cohort evidence audit, approved migration plan and separate launch authorization. All activation flags remain false.
