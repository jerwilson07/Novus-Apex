import copy
import csv
import io
import unittest
from cp_migration_readback import make_csv,POLICY_COMMIT,safe_cell

def doc():
    return {"nonce":"n","generated_at":100,"report":{"diagnostic_only":True,"policy_commit":POLICY_COMMIT,
        "roster_revalidated_at":99,"summary":{"authorized_role_changes":0,"final_placements":0},
        "members":[{"discord_id":1,"wom_id":2,"membership":"member","rsn":"-Vecs","rank":"paladin",
            "completed_months":6,"status":"diagnostic_candidate","positive_achievements":{"master ca":500},
            "provider_candidate_cp":500,"candidate_rank":"duellist","final_placement_ready":False}],
        "unlinked_members":[{"discord_id":3,"status":"primary_unresolved","actual_rank":"squire"}]}}

class ReadbackTests(unittest.TestCase):
    def test_csv_and_formula_guard(self):
        data,count=make_csv(doc(),"n",100)
        rows=list(csv.reader(io.StringIO(data.decode("utf-8-sig"))))
        self.assertEqual(count,2)
        self.assertEqual(rows[1][2],"'-Vecs")
        self.assertEqual(rows[1][7],"duellist")
        self.assertEqual(rows[2][7],"")
        self.assertEqual(safe_cell("=1+1"),"'=1+1")
    def test_stale_mismatched_cp_and_duplicate_withheld(self):
        for mutate in (
            lambda d:d["report"]["members"][0].update(provider_candidate_cp=501),
            lambda d:d["report"]["members"][0].update(candidate_rank="expert"),
            lambda d:d["report"]["unlinked_members"][0].update(discord_id=1),
            lambda d:d["report"].update(roster_revalidated_at=-100000),
            lambda d:d["report"]["summary"].update(final_placements=1),
        ):
            d=doc();mutate(d)
            with self.assertRaises(ValueError):
                make_csv(d,"n",100)
