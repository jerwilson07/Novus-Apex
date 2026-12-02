# Novus private admin queue (v1)

The bot polls a private GitHub issue repository over outbound HTTPS; no public Railway domain, inbound server, or remote shell is needed. The queue is disabled unless all four environment variables are configured.

## Configuration

1. Create a dedicated **private** GitHub repository for the queue (preferred), with Issues enabled. An existing private repository can also be used if intentionally selected and its collaborators are appropriate. Never use a public bot source repository.
2. Create a fine-grained GitHub personal access token restricted to that one private repository, with **Issues: Read and write** and the mandatory **Metadata: Read**. Use an expiration and rotate the token as appropriate. No Contents, Actions, Administration, or organization permissions are needed.
3. In Railway > Novus Apex > Variables, set:
   - `NOVUS_ADMIN_GITHUB_TOKEN`: the new limited-scope GitHub token. Do not put it in an issue, repository, chat, or log.
   - `NOVUS_ADMIN_REPO`: the private queue repository in owner/name format.
   - `NOVUS_ADMIN_GITHUB_USER_ID`: the numeric GitHub account ID of the sole authorized command issuer (not Discord user ID).
   - `NOVUS_ADMIN_BINGO_CHANNEL_ID`: the numeric ID of the staff-only bingo planning text channel.
4. Deploy the reviewed code and confirm `Novus admin queue ready; actions=3` in the Apex logs. Issues created before initial activation are ignored.
5. Create a **new** issue with one exact title from the table below and an empty body. Only the configured numeric GitHub user can issue commands. Read the bot's result comment in the private repo, then close the issue. Do not edit/reopen old requests to retry. Create a new request only after checking any uncertain result.

| Issue title | Operation |
|---|---|
| `novus-admin: apex.health` | Discord readiness and last stored signup-sync timestamp/counts. No Discord changes. |
| `novus-admin: bingo.snapshot.preview` | Read the current form, deduplicate latest responses per RSN, report aggregate counts privately. No Discord changes. |
| `novus-admin: bingo.snapshot.publish` | Fetch the current form and render the existing registration-dashboard graphic. Publish image only in the configured staff-only channel; subsequent requests update the existing bot-owned report. Verify attachment readback and return the message link. |

## Controls

- Exact allowlist, empty input body, one numeric GitHub issuer, private-repo check before operations and before returning results.
- No arbitrary commands, SQL, URLs, Discord channels, roles or message content from the caller. No API keys or bot tokens in issues or response comments.
- Check guild identity, effective staff-only channel access and Discord permissions before publication. No public fallback.
- Persist request state before work; no automatic reexecution after failure or uncertain interruption. Persist the report's message ID and recover an existing uniquely named bot attachment if necessary.
- Existing 30/40/etc. Council milestone workflow is independent and unchanged.
- Removing the queue token/config or revoking the token disables the queue on the next deployment / authentication check. Existing bot functionality does not depend on this interface.
- This phase does not yet include WOM/RuneProfile player audits, membership/CA changes or other bots. Add those later as separate narrowly scoped actions only after their live data paths and safe review boundaries are verified.

## Smoke test after enabling

1. Health command: expect an online result with a timestamp or a clear no-sync status.
2. Preview command: compare aggregate response count to the Google form and check that no Discord message appears.
3. Publish command: check the private channel and readback link; repeat with a new issue and confirm the same message is edited.
4. Verify a command from a different account, unknown title, or nonempty body is ignored. Verify the public-channel guard fails closed in a nonproduction test environment. Do not temporarily make the actual planning channel public.
