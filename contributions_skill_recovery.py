"""Opt-in observation-only skill grant recovery; never sends a role request."""
import asyncio
import logging
import os
from pathlib import Path
from datetime import datetime, timezone

from contributions_policy import GUILD_ID
from contributions_skill_grant_journal import SkillGrantJournal
from contributions_skill_review import live_role_ids

log = logging.getLogger(__name__)


class SkillGrantRecovery:
    def __init__(self,journal,*,clock=None,environ=None):
        self.journal=journal
        self.clock=clock or (lambda:datetime.now(timezone.utc))
        self.env=os.environ if environ is None else environ
        self.cursor=0
        self.last_summary=None

    async def cycle(self,guild,*,limit=20):
        if (self.env.get("CP_SKILL_RECOVERY_ENABLED")!="true"
                or getattr(guild,"id",None)!=GUILD_ID):
            return None
        records=await asyncio.to_thread(self.journal.pending_recovery,after=self.cursor,limit=limit)
        for record in records:
            if self.env.get("CP_SKILL_RECOVERY_ENABLED")!="true":
                break
            now=int(self.clock().timestamp())
            # Give an in-flight grant request time to finish. Recovery never
            # assumes absence means a Discord request failed.
            if now-record.changed_at<120:
                continue
            present=None
            try:
                member=await guild.fetch_member(record.intent.member_id)
                roles=live_role_ids(member,GUILD_ID,record.intent.member_id)
                present=record.intent.role_id in roles
            except Exception:
                pass
            if self.env.get("CP_SKILL_RECOVERY_ENABLED")!="true":
                break
            await asyncio.to_thread(self.journal.observe,record.intent.action_id,present,
                                    now=int(self.clock().timestamp()))
        self.cursor=records[-1].intent.action_id if len(records)==limit else 0
        summary=await asyncio.to_thread(self.journal.open_summary)
        if summary!=self.last_summary:
            log.info("Skill grant recovery: reserved=%s dispatching=%s uncertain=%s",
                     summary["reserved"],summary["dispatching"],summary["uncertain"])
            self.last_summary=summary
        return summary


def configured_skill_recovery(authority=None,environ=None):
    env=os.environ if environ is None else environ
    if env.get("CP_SKILL_RECOVERY_ENABLED")!="true":
        return None
    if authority is not None:
        return SkillGrantRecovery(authority.journal,environ=env)
    root=Path("/data")
    directory=root/"clan_points"
    path=directory/"skill-grants.sqlite3"
    if (not os.path.ismount(root) or directory.is_symlink()
            or path.is_symlink() or not path.is_file()):
        raise ValueError("Existing persistent skill grant journal required")
    # No pins are provided; this journal cannot reserve approved intents.
    return SkillGrantRecovery(SkillGrantJournal(path),environ=env)
