# Novus Dink migration and plugin guide (staged, not active)

## Member-facing plugin-channel copy (publish only when the test endpoint is verified)

**Dink | Recommended RuneLite plugin**

Dink automatically shares configured loot and achievement notifications with Novus. The existing #drops feed and personal notifications will continue working.

- Install or update Dink through the RuneLite Plugin Hub.
- Existing Novus Dink users should keep their current settings. Before any migration, save a private backup using `::dinkexport all`; never share this backup.
- Retain the approved 1M GP loot notification and screenshot thresholds, with loot screenshots enabled.
- Once Council publishes the verified migration instructions, add the Novus receiver to the Loot webhook override on a separate line while retaining every URL already effective for Loot. If Loot currently uses Primary Webhook URLs, copy those existing effective URLs into the override first. Do not reset Dink.
- The approved Dynamic Config URL will be provided separately after testing. Existing settings and other notification types should stay unchanged.
- Contact Council for setup help. Do not publish webhook credentials or private backups.

Dink remains recommended, not mandatory. Clan Points are not active.

## Staff release gates

Target plugin channel ID: 1533515590243844308.
Existing drops channel ID: 1532827868155871342.
Existing Discord webhook and all unrelated settings remain intact.

1. Verify the actual exported Dink configuration privately. Compare effective Loot destinations before and after migration, including when no override exists. Never store credentials in Git.
2. Verify the receiver with synthetic requests and genuine sanitized payloads in a private observation-only environment. Test structured item IDs, quantity, source, screenshots, retries and duplicate handling, and raid party evidence for CoX, ToB, ToA and TFA. Missing or conflicting party evidence is not solo proof.
3. Resolve the reporter and eligible registered main/clan alts through Novus Sync and the current WOM roster; treat Dink player hash as a correlation signal, not authentication. A shared endpoint alone does not authenticate a submitted drop.
4. Verify exact Dynamic Config behavior for the installed Dink version and confirm it does not overwrite unrelated notification settings or expose credentials. No endpoint URL or secret is embedded in this guide.
5. Compare the existing #drops notifications before and after the migration. No new Discord posts, DMs, role changes, historical backfill or point awards in observation-only testing.
6. Council approval is required before public migration instructions or enabling live scoring, review posting, and promotion integration.

Reference: https://github.com/pajlads/DinkPlugin/blob/master/README.md (webhook overrides, multiple URLs and config backup/import semantics). The screenshot-derived parser in this branch is not a verified live receiver.
