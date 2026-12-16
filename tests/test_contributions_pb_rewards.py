import unittest
from contributions_ranking_preview import preview_pb_reward
from contributions_pb_approval import approval_snapshot,encoded_snapshot
from contributions_policy import GUILD_ID

class PBRewardTests(unittest.TestCase):
    def test_schedule_and_exclusions(self):
        for rank,points in enumerate((50,35,25,10,10),1):
            self.assertEqual(preview_pb_reward(rank,6000,None,verified_active=True,verified_evidence=True),
                             {"status":"preview","points":points})
        for placement in (None,6):
            self.assertEqual(preview_pb_reward(placement,6000,None,verified_active=True,verified_evidence=True)["points"],0)
        for previous in (6000,5400):
            self.assertEqual(preview_pb_reward(1,6000,previous,verified_active=True,verified_evidence=True)["status"],"not_improved")
        for flag in ("historical","already_awarded"):
            self.assertEqual(preview_pb_reward(1,6000,None,verified_active=True,verified_evidence=True,**{flag:True})["points"],0)
        self.assertEqual(preview_pb_reward(1,6000,None)["points"],0)

    def row(self,sid,ids,ms):
        return {"id":sid,"guild":GUILD_ID,"status":"approved","category":"Raids","activity":"Chambers of Xeric",
                "variant":"Duo","member_ids":ids,"ms":ms,"reviewer":99,"submitter":98,"proof":"archive:test",
                "pb_date":"2026-12-15","updated":"2026-12-15T12:00:00+00:00"}

    @staticmethod
    def unique(rows,limit):
        from contributions_pb_approval import member_ids
        seen=set()
        out=[]
        for r in rows:
            key=tuple(sorted(member_ids(r)))
            if key in seen:
                continue
            if len(out)>=limit and r["ms"]!=out[-1]["ms"]:
                break
            seen.add(key)
            out.append(r)
        return out

    @staticmethod
    def rank(rows):
        previous=None
        rank=0
        for i,r in enumerate(rows,1):
            if r["ms"]!=previous:
                rank=i
                previous=r["ms"]
            yield rank,r

    def capture(self,row,prior):
        return approval_snapshot(row,prior,unique_results=self.unique,competition_ranked=self.rank)

    def test_per_participant_improvement_and_frozen_placement(self):
        row=self.row(42,"10,20",6000)
        previous=[self.row(1,"10,30",5400),self.row(2,"20,40",7200)]
        captured=self.capture(row,previous)
        self.assertEqual(captured["placement"],2)
        self.assertEqual(captured["proposed_cp"],{"20":35})
        self.assertEqual(captured["prior_best_ms"],{"10":5400,"20":7200})
        self.assertEqual(encoded_snapshot(captured),encoded_snapshot(captured))
        self.assertEqual(self.capture(row,[])["proposed_cp"],{"10":50,"20":50})
        self.assertEqual(captured["proposed_cp"],{"20":35})

    def test_tied_rank_and_self_review(self):
        row=self.row(42,"10,20",6000)
        self.assertEqual(self.capture(row,[self.row(1,"30,40",6000)])["placement"],1)
        with self.assertRaises(ValueError):
            self.capture(dict(row,reviewer=20),[])
        with self.assertRaises(ValueError):
            self.capture(row,[self.row(1,"",7200)])
