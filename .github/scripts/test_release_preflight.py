"""Verify candidate Compose resolves private host inputs before any image upload."""
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import test_desktop_automation_deploy_check as fixtures
import release_preflight as subject


class CandidateTests(unittest.TestCase):
    def setUp(self):
        fixtures.PreflightTests.setUp(self)
        self.config["name"] = "custom-project-name"
    def test_candidate_checks_database_and_uses_host_paths(self):
        config = self.config
        config["services"]["backend-api"] = {"environment": dict(config["services"]["desktop-automation"]["environment"])}
        results = [subprocess.CompletedProcess([],0,json.dumps(config),""),
                   subprocess.CompletedProcess([],0,"running-backend\n",""),
                   subprocess.CompletedProcess([],0,json.dumps(["DATABASE_URL=ci-test"]),""),
                   subprocess.CompletedProcess([],0)]
        with patch.object(subject, "check") as check, patch.object(subject.subprocess,"run",side_effect=results) as run:
            subject.run(self.root, self.root/"candidate.yml", "ci-1-12345678")
        check.assert_called_once_with(config, self.root/"nginx/default.conf")
        first = run.call_args_list[0]
        self.assertIn("--project-directory", first.args[0])
        self.assertIn(str(self.root/".env"), first.args[0])
        self.assertTrue(first.kwargs["capture_output"])
        self.assertIn("--tenant-id", run.call_args_list[3].args[0])
        self.assertIn("label=com.docker.compose.project=custom-project-name", run.call_args_list[1].args[0])

    def test_unresolvable_private_config_does_not_expose_stderr(self):
        secret="password=never-print"
        with patch.object(subject.subprocess,"run",return_value=subprocess.CompletedProcess([],1,"",secret)):
            with self.assertRaisesRegex(ValueError,"could not resolve") as error:
                subject.run(self.root,self.root/"candidate.yml","ci-1-12345678")
        self.assertNotIn(secret,str(error.exception))

    def test_shared_auth_mismatch_rejects_before_database_probe(self):
        config=self.config
        config["services"]["backend-api"]={"environment":{"DATABASE_URL":"different"}}
        with patch.object(subject,"check"), patch.object(subject.subprocess,"run",return_value=subprocess.CompletedProcess([],0,json.dumps(config),"")) as run:
            with self.assertRaisesRegex(ValueError,"share DATABASE_URL"):
                subject.run(self.root,self.root/"candidate.yml","ci-1-12345678")
            self.assertEqual(run.call_count,1)

    def test_database_cutover_is_not_checked_against_wrong_database(self):
        config=self.config
        config["services"]["backend-api"]={"environment":dict(config["services"]["desktop-automation"]["environment"])}
        results=[subprocess.CompletedProcess([],0,json.dumps(config),""),
                 subprocess.CompletedProcess([],0,"backend\n",""),
                 subprocess.CompletedProcess([],0,json.dumps(["DATABASE_URL=old-database"]),"")]
        with patch.object(subject,"check"), patch.object(subject.subprocess,"run",side_effect=results):
            with self.assertRaisesRegex(ValueError,"database differs"):
                subject.run(self.root,self.root/"candidate.yml","ci-1-12345678")

    def test_missing_current_backend_or_database_denial_fails(self):
        config=self.config
        config["services"]["backend-api"]={"environment":dict(config["services"]["desktop-automation"]["environment"])}
        for output, code, expected in (("",0,"exactly one"),("a\nb\n",0,"exactly one"),("backend\n",1,"tenant/desktop Tool")):
            results=[subprocess.CompletedProcess([],0,json.dumps(config),""),subprocess.CompletedProcess([],0,output,""),subprocess.CompletedProcess([],0,json.dumps(["DATABASE_URL=ci-test"]),""),subprocess.CompletedProcess([],code)]
            with self.subTest(output=output), patch.object(subject,"check"), patch.object(subject.subprocess,"run",side_effect=results):
                with self.assertRaisesRegex(ValueError,expected):
                    subject.run(self.root,self.root/"candidate.yml","ci-1-12345678")


if __name__ == "__main__":
    unittest.main()
