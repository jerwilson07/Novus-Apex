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
