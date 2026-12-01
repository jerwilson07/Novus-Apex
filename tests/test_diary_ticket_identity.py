import unittest
from types import SimpleNamespace as Obj
from diary import diary_topic_owner,diary_opening

class DiaryTicketIdentityTests(unittest.TestCase):
    def test_topic_owner(self):
        self.assertEqual(diary_topic_owner("Ticket #240 - Type: PvM Diary - Created by: <@123>"),123)
        self.assertIsNone(diary_topic_owner("PvM Diary"))
    def test_closed_ticket(self):
        def opening(disabled):
            return Obj(author=Obj(bot=True),components=[Obj(children=[Obj(label="Close",disabled=disabled),Obj(label="Delete",disabled=False)])])
        self.assertTrue(diary_opening(opening(False)))
        self.assertFalse(diary_opening(opening(True)))
