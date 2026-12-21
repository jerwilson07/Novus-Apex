# Private CP migration authorization (prelaunch)

The December 20 decision is to retain existing verified tenure dates but require
the new CP thresholds for all membership ranks. Existing tenure rank roles are
not grandfathered. The legacy cap and exceptions remain in the draft solely for
read-only comparison with superseded scenarios; grandfather=false disables them.
Full-member access and non-tenure roles remain separate.
Unresolved or stale evidence is held, not a zero CP balance or an executable
demotion. The 16 historical achievement keys and primary-only rule are unchanged.

The feature is disabled by default. Do not enable on production before Council
has approved the complete policy and an exact private review export. Configure
the following independently in the private Apex service, never the repository:

* CP_MIGRATION_REVIEW_ENABLED=true
* CP_MIGRATION_REVIEW_FINGERPRINT: exact reviewed simulation SHA-256
* CP_MIGRATION_APPROVED_POLICY_JSON: approved versioned policy JSON, not the draft
* CP_MIGRATION_APPROVED_POLICY_DIGEST: SHA-256 of canonical JSON (sorted keys,
  compact separators, ASCII escaped)
* CP_MIGRATION_CUTOFF: frozen UTC timestamp in canonical ledger format
* CP_MIGRATION_SIGNING_KEY: new 32-byte random secret, lowercase hex

The policy must explicitly preserve tenure, require rank CP, and reject rank
grandfathering. Keep all live award/role execution entrypoints disabled.
The signing key is separate from Sync or web credentials.

Staff review the pinned private JSON export before signing. Use
`/migrationreview staff` with the manifest attachment, confirmation REVIEW, and
an optional JSON array of exact receipt keys covered by the review. If no
selection is supplied, the signer explicitly reviews all receipts except their
own. Another current staff member must review their own receipts; no overlapping
or incomplete scopes can authorize a plan. Staff review files expire after 24h.

Council reviews the exact manifest and the staff signoffs. Combine the signed
staff review objects into one JSON array, preserving each object unchanged.
Use `/migrationreview council` with the same manifest, the review array,
deferred=defer-all-held, confirmation=AUTHORIZE. The signed approval expires
after 15 minutes and authorizes only the CP receipt batch, never role changes.
The commands cannot open the ledger, award CP, or change roles.

Keep files private; do not send signed tickets to public channels. A separately
approved execution adapter must revalidate fresh roster, ledger, proof, staff
roles and the exact pinned policy before applying the batch. Rebuild the review
if the source changes. A separately approved placement plan must recalculate
lifetime CP after the batch, retain tenure, check all actual gates, and defer
unresolved members. No automatic activation is implied by signing.
