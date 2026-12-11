import unittest
from types import SimpleNamespace as Obj
from diary import diary_topic_owner,diary_opening,native_diary_owner,native_diary_receipt,SYNC

class DiaryTicketIdentityTests(unittest.TestCase):
    def test_topic_owner(self):
        self.assertEqual(diary_topic_owner("Ticket #240 - Type: PvM Diary - Created by: <@123>"),123)
        self.assertIsNone(diary_topic_owner("PvM Diary"))
    def test_closed_ticket(self):
        def opening(disabled):
            return Obj(author=Obj(bot=True),components=[Obj(children=[Obj(label="Close",disabled=disabled),Obj(label="Delete",disabled=False)])])
        self.assertTrue(diary_opening(opening(False)))
        self.assertFalse(diary_opening(opening(True)))

    def test_native_receipt_requires_sync_and_exact_identity(self):
        uid=123456789012345678
        self.assertEqual(native_diary_owner(f"novus-native-ticket:v1:pvm-diary:{uid}"),uid)
        self.assertIsNone(native_diary_owner(f"novus-native-ticket:v1:application:{uid}"))
        msg=Obj(author=Obj(id=SYNC),webhook_id=None,channel=Obj(id=456),
                components=[Obj(children=[Obj(custom_id="novus:ticket:v1:archive",disabled=False)])],
                embeds=[Obj(title="NOVUS | PvM Diary Application",fields=[Obj(name="Applicant",value=f"<@{uid}>")])])
        self.assertTrue(native_diary_receipt(msg,456,uid))
        self.assertFalse(native_diary_receipt(msg,457,uid))
        self.assertFalse(native_diary_receipt(msg,456,uid+1))
        msg.author.id=999
        self.assertFalse(native_diary_receipt(msg,456,uid))
        msg.author.id=SYNC
        msg.webhook_id=1
        self.assertFalse(native_diary_receipt(msg,456,uid))
