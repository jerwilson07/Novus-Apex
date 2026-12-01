import unittest
from bot import submission_key

class CrossSubmitterTests(unittest.TestCase):
 def test_identical_team_proof_from_another_member_is_same_key(self):
  a=submission_key(1,2,"Raids","Theatre of Blood","Duo","2,3",120000,None,"digest")
  b=submission_key(1,3,"Raids","Theatre of Blood","Duo","3,2",120000,None,"digest")
  self.assertEqual(a,b)
  self.assertNotEqual(a,submission_key(1,3,"Raids","Theatre of Blood","Duo","3,2",120000,None,"other"))
