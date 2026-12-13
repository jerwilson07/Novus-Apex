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

## Current Novus server baseline (export supplied December 12, 2026)

This is a deliberately credential-free summary of the actual configuration. Do not import it as a replacement configuration. The supplied export contains a live Discord webhook URL; rotate it before distributing a replacement configuration. Keep the replacement URL out of source control and logs.

| Setting | Current value |
| --- | --- |
| Primary webhook and Loot, Pet, Collection, Combat Task, Clue and PK overrides | Same Discord destination; URL omitted |
| Loot | Enabled; minimum value 1000000 GP; screenshots enabled, screenshot minimum 1000000 GP |
| Loot filters | Source denylist Einar; rarity threshold 0; rarity/value intersection true; include player and gambles; exclude clue scrolls; no PK redirect; loot icons disabled |
| Collection log | Enabled; screenshots enabled; denylist Dwarf remains |
| Pets | Enabled; screenshots enabled; duplicates included |
| Combat tasks | Enabled; MASTER minimum tier; screenshots enabled |
| Clues | Enabled; EASY minimum tier; minimum value 1000000 GP; screenshots enabled, minimum 1000000 GP; show items disabled |
| PK | Enabled; minimum value 1000000 GP; screenshots and location enabled; skip safe kills true; skip friendly kills false |
| Other regular notifications | Kill count/PB, levels, quests, diaries, deaths, Slayer, speedruns, high gambles, trade, GE, storage, external and chat disabled |
| Presentation | Rich embeds enabled; color #FFF40098; footer Powered by Dink; screenshot scale 100; client frame excluded |
| Metadata | Discord user, clan name, group iron clan name, location enabled |
| Seasonal | Leagues notifications enabled; FORWARD_TO_LEAGUES policy; minimum task tier MASTER |
| Network | Timeout 15, retries 3, retry delay 2000, image write timeout 30 |

The existing Loot notification template is:
```
%USERNAME% has looted: 

%LOOT%
From: %SOURCE%
```

Migration must preserve this template and every existing effective destination, along with all unrelated settings. Start with Loot only; other categories remain unchanged until a separate verified receiver scope is approved. No public webhook values, live changes or scoring are authorized by this baseline.

## Verified upstream behavior (December 12, 2026)

- The exact loot-enable configuration key is `lootEnabled` (Java method `notifyLoot`); the existing draft used the correct key.
- Dynamic Config is a flat JSON map of setting keys. Dink imports on startup, URL change and periodic refresh (at least three hours between refresh checks). Only supplied recognized settings are modified. Webhook lists merge by default unless Overwrite Webhooks is selected; non-list settings supplied in the map can overwrite personal values.
- A nonempty loot override replaces the effective primary destination. Preserve the effective original destinations before adding a pilot receiver. Do not distribute a shared config that silently changes personal notifications.
- Dink sends JSON without images and multipart `payload_json` + optional `file` with images. Parse structured `extra` fields, not text or embeds.
- Documented party lists are available for CoX, ToB, ToA and TFA only. ToA `amascutMetadata.teamSize` can be cross-checked against the reported list; discrepancy or missing party stays unresolved. Other bosses, including Corp and Nex, require independent group evidence. Dink KC depends on RuneLite Loot Tracker.
- CA minimum tier filters the individual task before threshold detection. A final Master task unlocking Grandmaster rewards is suppressed if the minimum is Grandmaster. Do not promise tier unlocks regardless of the task filter. Keep existing clan settings unless staff separately approves a change; RuneProfile-based milestone recognition is a separate possible feature.

Upstream references: [configuration](https://github.com/pajlads/DinkPlugin/blob/master/src/main/java/dinkplugin/DinkPluginConfig.java), [import implementation](https://github.com/pajlads/DinkPlugin/blob/master/src/main/java/dinkplugin/SettingsManager.java), [JSON protocol](https://github.com/pajlads/DinkPlugin/blob/master/docs/json-examples.md), [CA notifier](https://github.com/pajlads/DinkPlugin/blob/master/src/main/java/dinkplugin/notifiers/CombatTaskNotifier.java).

## Staff release gates

Target plugin channel ID: 1533515590243844308.
Existing drops channel ID: 1532827868155871342.
Existing Discord feed and unrelated settings remain intact; rotate the exposed credential securely before distribution.

1. The current server baseline has been reviewed; verify the rotated destination privately. Compare effective Loot destinations before and after migration, including when no override exists. Never store credentials in Git.
2. Verify the receiver with synthetic requests and genuine sanitized payloads in a private observation-only environment. Test structured item IDs, quantity, source, screenshots, retries and duplicate handling, and raid party evidence for CoX, ToB, ToA and TFA. Missing or conflicting party evidence is not solo proof.
3. Resolve the reporter and eligible registered main/clan alts through Novus Sync and the current WOM roster; treat Dink player hash as a correlation signal, not authentication. A shared endpoint alone does not authenticate a submitted drop.
4. Verify exact Dynamic Config behavior for the installed Dink version and confirm it does not overwrite unrelated notification settings or expose credentials. No endpoint URL or secret is embedded in this guide.
5. Compare the existing #drops notifications before and after the migration. No new Discord posts, DMs, role changes, historical backfill or point awards in observation-only testing.
6. Council approval is required before public migration instructions or enabling live scoring, review posting, and promotion integration.

Reference: https://github.com/pajlads/DinkPlugin/blob/master/README.md (webhook overrides, multiple URLs and config backup/import semantics). The staged receiver is observation-only. No genuine sanitized RuneLite payloads or cross-project registry transport have been verified yet; do not publish the pilot URL or enable scoring.
