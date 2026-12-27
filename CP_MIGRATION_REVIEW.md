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

## Separate execution maintenance (disabled by default)

The release candidate adds an independent `/migrationexecute` group. The
production deployment should not enable it until Council approves the exact
policy and review, backs up the existing ledger, stops other CP writers, and
confirms a single maintenance replica. All responses are private. No startup
job executes a batch or rank change.

* Set private `CP_MIGRATION_RECOVERY_ATTESTATION` only after an operator
  independently verifies Apex and Sync off-volume copies, rehearses an isolated
  restoration and verifies the pre-change Discord role/tenure snapshot. It is
  an operator attestation cross-checked against the immutable authenticated
  reciprocal recovery receipt and both actual retained ciphertext hashes on
  Apex, not an unchecked operator declaration. The JSON
  must contain exactly: `manifest_fingerprint` (pinned review), `policy_digest`
  (pinned approved policy), `verified_at` (canonical UTC timestamp with
  microseconds, exactly the persisted pair receipt verification timestamp,
  after the cutoff and no more than 24 hours old),
  `apex_backup_ref` and `sync_backup_ref` (distinct `sha256:<64-hex>`
  ciphertext hashes from that receipt, not local file paths), `role_snapshot_sha256` (SHA-256
  of the independently retained snapshot), and the two literal booleans
  `off_volume_restore_verified` and `role_snapshot_verified` set to true.
  Keep the dedicated recovery key, token and exact manifest scope configured
  with the recovery exchange disabled. Both checkpoints must have been created
  after the cutoff and before the verification timestamp. A retry never
  renews an old receipt. Do not record an attestation if backups or role
  snapshot are unavailable.
  Missing, stale or mismatched attestations block execution configuration and
  are checked again before CP and rank writes. Never include storage credentials,
  member data or signed download links in the attestation.
* `CP_MIGRATION_EXECUTION_ENABLED=true` plus
  `CP_MIGRATION_MAINTENANCE=true` is a separate opt-in. Stop review, drop,
  PB, weekly/CA, rejoin, Dink, notification, schema initialization/upgrade,
  and manual achievement capture flags during maintenance. Read-only rank
  reports may remain available. Confirm the prior replica is stopped before
  executing; the executor also acquires the normal recovery worker's
  `review-runtime.lock` alongside its existing maintenance lock. A held lock
  blocks checkpoint and ledger access, including during a rolling restart.
  Schema initialization uses the same fence; started SQLite writes are drained
  before releasing it on cancellation. Resume normal capture only after
  maintenance is exited. This fence does not replace independent backups.
* `CP_MIGRATION_EXECUTOR_READ_TOKEN` is independently generated and scoped to
  the authenticated retained migration audit on Sync. The existing rank
  evidence transport and verified manual screenshot archive must be available.
* `/migrationexecute cp`: the Council signatory uploads the exact manifest and
  their signed CP approval and explicitly types APPLY CP. The batch is atomic
  and rechecks current primary roster, evidence, policy, ledger and reviewers.
  The retained provider audit must match the reviewed manifest and be no more
  than 24 hours old at execution, even though the diagnostic portal can display
  an older retained report. Refresh and review a new manifest if expired;
  do not overwrite the prior report or use a fresh response timestamp as a
  substitute for the original audit timestamp.
  Under the exclusive maintenance lock, each CP execution attempt first makes a
  fresh, private SQLite checkpoint of the existing review ledger and manual
  achievements archive. The checkpoint includes WAL commits, hashes and a
  scratch restoration check; failure prevents opening the ledger writer.
  The result reports the checkpoint ID. Up to eight local checkpoints are
  retained without automatic deletion. This is same-volume recovery only:
  an independently retained off-volume backup and current Discord role/tenure
  snapshot are still required before production activation. Never restore
  these files over live databases while services are running.
* Rank maintenance is an additional opt-in
  `CP_MIGRATION_RANK_EXECUTION_ENABLED=true`. It requires the approved policy
  to enable promotion, and every actual role write requires freshly authenticated
  exclusive Apex active-rank progression ownership from Sync. Confirmed genuine
  departures remain Sync's clan-membership safety revocation (all nine tenure
  roles); Apex rechecks full-member eligibility and observed rank roles at the
  last member fetch and holds on drift. Leave the legacy owner unchanged
  until final release approval.
* `/migrationexecute preview`: the actual post-batch lifetime ledger and fresh
  Sync rank/tenure evidence generate a private JSON plan. It includes no role
  authorization. Held rows remain held; manually backed lower-bound evidence
  cannot independently authorize a demotion.
* `/migrationexecute sign_rank`: Council reviews a specific member and enters
  the expected rank and CP; a lower placement or prestige rank additionally
  needs explicit confirmation. Self-signoff is prohibited.
* `/migrationexecute rank`: only the current Council signatory may execute
  their unexpired single-member approval; the server re-derives the exact row
  before applying and journals only the tenure-role transition. No tenure or
  membership changes are made. A shared-volume lock prevents simultaneous
  migration operations.

A role API interruption may leave a prepared journal change. Do not blindly
retry after the member's observed roles have changed: the fresh placement check
will fail closed, and the recorded transition must be reconciled/recovered
using the tested journal before another change. CP reversal and role journal
recovery are separate administrative decisions, not part of a normal execution
command. The approved policy and release configuration remain inactive until
the actual launch decision.

The rank recovery journal and restoration routines are internal maintenance tools only. Do not expose journal or restore commands in Discord. Interrupted changes require an explicitly authorized operator recovery, with the original journal and current role/identity checks preserved.

For an Apex checkpoint independently retained and retrieved into a private staging
folder, run the internal Python helper `verify_retrieved_checkpoint(path, manifest_fingerprint)`
from `contributions_migration_backup`. It checks the pinned receipt, file inventory,
byte lengths, SHA-256, schema and full SQLite integrity in disposable restored copies.
It does not touch the live databases, attest storage independence, verify Sync's
backup or verify Discord roles. A successful check is only one component of the
operator recovery evidence; never issue the recovery attestation from this result alone.
