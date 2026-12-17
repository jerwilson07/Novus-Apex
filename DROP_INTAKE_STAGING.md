# Shared drop intake staging

December 17, 2026 · development/ranking-launch only

This supersedes older drop split examples in CONTRIBUTIONS_RELEASE.md. Loot uses 1M GP per CP, an individual-item 1M minimum, half-up rounding of each clan member's share, and the 250 CP per eligible person per drop cap. Duos require two eligible clan members; larger teams may contain at most one independently confirmed guest. The guest receives no points and is excluded from the CP divisor and public clan party list. The full verified encounter party remains private audit evidence.

## Shared paths

- Manual: item_choices supplies bounded exact-ID autocomplete; manual_claim uses the authenticated Discord member's current linked primary. The full party is explicitly claimed. No user-provided price is accepted.
- Dink: dink_claim normalizes one selected item from a persisted, authenticated observation. The sanitized receiver preserves party size and malformed-item/party conflict markers. The observation is not verified loot.
- Review: queue_verified_claim rechecks current account ownership, item, quantity and source against independently verified evidence, then invokes the identical catalogue-bound pending review for both transports. Canonical independent game event identity plus item ID deduplicates submissions. Conflicting proof or valuation cannot replace an existing record.
- The retained valuation records clan-only team size/clan party and full encounter team size/party separately. The DT2 resolver cannot fall back to an older unverified component conversion; correct encounter aliases are retained for evidence comparison.

## Not activated

The code does not install a Discord slash command, publish cards, award CP, change roles, or consume the live Dink observation volume. Still required: the manual Discord modal and durable screenshot receipt, live receiver transport/readback, independent staff attestation workflow and verified canonical event identity, fixed unlock/pet intake, common card publication, approved catalogue/launch policy, and Council pilot validation. Do not replay old valuation records into the new policy; conflicting records need private reconciliation. Existing activation flags remain false.

## Manual Discord pilot and proof receipt (Dec 17)

- `install_manual_drop` explicitly adds a guild-scoped command to the supplied tree without syncing it. A caller must provide a bounded pilot account allowlist; the modal is restricted to the existing #drops channel and verified members/trials. Submission revalidates authoritative Sync membership and fresh Discord roles after proof download. Never register this module automatically until the pilot is approved.
- Exact catalogue item autocomplete precedes the native modal (encounter, quantity, comma/newline-separated full party, one to four PNG/JPEG/WebP uploads, each no more than 8 MB). The receipt identifies the interaction, not the OSRS event. Actual screenshots are decoded and their exact bytes, metadata, and manifest committed together in the private evidence archive. Readback happens before confirmation. Corrupt or conflicting retries are held.
- `DropThreadArchive` can mirror originals to an explicitly configured, active Apex-owned private thread under #drops. Per-image delivery receipts prevent blind re-posts; exact bot ownership, message identity and attachment bytes are verified. Failed/ambiguous thread copies do not remove the authoritative local originals. The optional pilot callback invokes the mirror only after receipt readback. No thread is created or selected by this change, and no Discord command is registered or synced in production.
- `queue_attested_receipt` requires the separately authenticated staff verifier to reference the retained screenshot and establish the canonical event, then calls the shared draft review queue. No points are credited by submission or mirroring. Fixed rewards and pets still require their own evidence input. Public review card publication, actual proof thread configuration, live Dink storage transport and Council verification remain outstanding.


## Signed Dink observation readback (Dec 17)

The private transport and durable Apex import are implemented; deployment and real receipt verification remain outstanding.

- Isolated receiver: enable only after approval with DINK_OBSERVATION_EXPORT_ENABLED=true, a new independent 32-byte hex DINK_OBSERVATION_EXPORT_KEY, and DINK_OBSERVATION_EXPORT_WOM_ID for the registered pilot's exact primary WOM account. Signed request/response, freshness, replay rejection, bounded scans and proof sizes; no raw webhook, account fingerprint or token export.
- Apex recovery-only runtime: CP_DINK_OBSERVATION_IMPORT_ENABLED=true, CP_DINK_OBSERVATION_WOM_ID, CP_DINK_OBSERVATION_HTTPS_ORIGIN and CP_DINK_OBSERVATION_HTTPS_HOST (exact Railway HTTPS endpoint), and the same dedicated export key. Requires CP_REVIEW_RUNTIME_ENABLED=true and persistent mounted proof storage. The runtime polls at most one page per minute, retaining only private receipts, never approving an award.
- Monotonic receiver sequence persists through retention. The importer commits retained screenshot, immutable metadata and cursor in one transaction. Screenshotless observations remain metadata only; malformed images stay uncommitted. A changed stream or retention gap stops the importer for staff reconciliation. On first activation, staff must review existing history; CP_DINK_OBSERVATION_INITIAL_CURSOR defaults to zero and can be set to an explicitly reconciled predecessor only before the first state is created. No automated skip/reset or backfill.
- Independent staff attestation, canonical event identity and shared draft review remain mandatory. Neither transport enables CP, modifies roles, creates public posts, or publishes proof. No live credentials, deployment flags or Discord channels were changed. Confirm the next genuine eligible Dink receipt in the durable archive before wider rollout.
