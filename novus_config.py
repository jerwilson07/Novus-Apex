"""Confirmed Novus Discord IDs. Keep environment overrides in their consumers."""
from novus_emojis import EMOJIS, EMOJI_DATA

from novus_channels import GUILD_ID, GENERAL_CHAT_ID, SYNC_BOT_ID, COUNCIL_CHAT_ID, MEMBERSHIP_BRIDGE_THREAD_ID, DIARY_TICKET_CATEGORY_ID
from novus_roles import COUNCIL_IDS, STAFF_IDS, MEMBER_ROLE_ID, CLAN_FRIEND_ROLE_ID, DIARY_RANK_IDS

NOVUS_CHECK = EMOJIS["neoncheck"]

NOVUS_ADDED_BOSS_EMOJIS={
 "Chambers of Xeric":EMOJIS["cox"],
 "The Hueycoatl":EMOJIS["huey"],
 "Nex":EMOJIS["nex"],
 "Amoxliatl":EMOJIS["amoxliatl"],
 "Hespori":EMOJIS["hespori"],
}
NOVUS_PB_TROPHY_IDS={
 1:EMOJI_DATA["pb1"][1],
 2:EMOJI_DATA["pb2"][1],
 3:EMOJI_DATA["pb3"][1],
}
